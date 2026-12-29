"""A 股红利研究院 V4 五维打分、三态硬筛选、缺失维度显式化与排雷引擎。"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.dividend_metrics import parse_date_safe

RULE_VERSION = "dividend-rules-v4.0"
FIN_KEYWORDS = ("银行", "保险", "金融", "证券", "信托", "农商行", "城商行")


def _clean_num(val: Any) -> Optional[float]:
    if val is None or (isinstance(val, float) and (np.isnan(val) or np.isinf(val))):
        return None
    try:
        num = float(val)
        return None if (np.isnan(num) or np.isinf(num)) else num
    except (TypeError, ValueError):
        return None


def _item(field: str, label: str, status: str, current: Any, threshold: Any, reason: str = "") -> Dict[str, Any]:
    return {
        "field": field, "label": label, "status": status,
        "current_value": current, "threshold": threshold, "reason": reason,
    }


class DividendScreener:
    """V4 打分与排雷引擎（三态缺失判定 + 有效维度重归一化 + 5年估值分位）。"""

    def __init__(self, rules: Dict[str, Any]) -> None:
        self.rules = rules
        self.universe = rules.get("universe", {})
        self.hard_filters = rules.get("hard_filters", {})
        self.weights = rules.get("scoring_weights", {})
        self.red_flags = rules.get("red_flags", {})
        self.benchmark = rules.get("benchmark", {})
        self.sector_spreads = rules.get("sector_target_spreads", {})

    @staticmethod
    def _clip_score(val: Any, low: float, high: float) -> float:
        num = _clean_num(val)
        if num is None or high == low:
            return float("nan")
        return float(np.clip((num - low) / (high - low), 0.0, 1.0) * 100.0)

    @staticmethod
    def _is_financial(row: pd.Series) -> bool:
        txt = f"{row.get('sector', '')} {row.get('name', '')}"
        return any(k in txt for k in FIN_KEYWORDS)

    @staticmethod
    def _pick_roe(row: pd.Series) -> Optional[float]:
        for k in ("official_roe_avg_3y_pct", "official_roe_pct", "roe_avg_3y_pct", "roe_pct"):
            v = _clean_num(row.get(k))
            if v is not None:
                return v
        return None

    @staticmethod
    def _pick_dy(row: pd.Series) -> Optional[float]:
        dy = _clean_num(row.get("dy_fy_pct"))
        return dy if dy is not None else _clean_num(row.get("dividend_yield_pct"))

    def resolve_target_yield(self, row: pd.Series) -> Tuple[Optional[float], str]:
        """手动填写 target_yield_buy_pct 优先，否则按 10Y 国债收益率 + 行业目标利差动态计算。"""
        manual = row.get("target_yield_buy_pct")
        if manual is not None and pd.notna(manual) and str(manual).strip() != "":
            m = _clean_num(manual)
            if m is not None:
                return round(m, 2), "手动覆盖"
        rf = float(self.benchmark.get("cn_10y_bond_yield_pct", 1.5497))
        sector = str(row.get("sector", ""))
        spread = self.sector_spreads.get(sector, self.benchmark.get("target_spread_buy_pct", 2.5))
        return round(rf + float(spread), 2), "动态利差锚"

    def check_universe_detail(self, row: pd.Series, as_of: date | None = None) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
        today = as_of or date.today()
        items: List[Dict[str, Any]] = []
        if self.universe.get("exclude_st", True):
            name = str(row.get("name") or "").strip()
            if not name:
                items.append(_item("name", "非ST/退市", "missing", None, "非ST/退", "名称缺失"))
            elif "ST" in name.upper() or "退" in name:
                items.append(_item("name", "非ST/退市", "fail", name, "非ST/退", "ST/退市警示"))
            else:
                items.append(_item("name", "非ST/退市", "pass", name, "非ST/退"))

        min_years = float(self.universe.get("exclude_new_stock_years", 3))
        list_raw = row.get("list_date")
        list_dt = parse_date_safe(list_raw)
        if list_dt is None:
            items.append(_item("list_date", "上市年限", "missing", None, f">={min_years:g}年", "上市日期缺失"))
        else:
            age_yrs = round((today - list_dt).days / 365.25, 1)
            if age_yrs < min_years:
                items.append(_item("list_date", "上市年限", "fail", age_yrs, f">={min_years:g}年", f"上市不足{int(min_years)}年"))
            else:
                items.append(_item("list_date", "上市年限", "pass", age_yrs, f">={min_years:g}年"))

        min_mcap = float(self.universe.get("min_market_cap_billion", 100))
        mcap = _clean_num(row.get("market_cap_billion"))
        if mcap is None:
            items.append(_item("market_cap_billion", "总市值(亿)", "missing", None, f">={min_mcap:.0f}", "市值缺失"))
        elif mcap < min_mcap:
            items.append(_item("market_cap_billion", "总市值(亿)", "fail", round(mcap, 2), f">={min_mcap:.0f}", f"市值<{min_mcap:.0f}亿"))
        else:
            items.append(_item("market_cap_billion", "总市值(亿)", "pass", round(mcap, 2), f">={min_mcap:.0f}"))

        reasons = [it["reason"] for it in items if it["status"] != "pass" and it["reason"]]
        return all(it["status"] == "pass" for it in items), items, reasons

    def check_universe(self, row: pd.Series, as_of: date | None = None) -> Tuple[bool, List[str]]:
        ok, _, reasons = self.check_universe_detail(row, as_of=as_of)
        return ok, reasons

    def check_hard_filters_detail(self, row: pd.Series) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
        hf = self.hard_filters
        items: List[Dict[str, Any]] = []

        min_dy = float(hf.get("min_dividend_yield_pct", 3.5))
        dy = self._pick_dy(row)
        if dy is None:
            items.append(_item("dy_fy_pct", "财年股息率(%)", "missing", None, f">={min_dy:.1f}%", "股息率缺失"))
        elif dy < min_dy:
            items.append(_item("dy_fy_pct", "财年股息率(%)", "fail", round(dy, 2), f">={min_dy:.1f}%", f"股息率<{min_dy:.1f}%"))
        else:
            items.append(_item("dy_fy_pct", "财年股息率(%)", "pass", round(dy, 2), f">={min_dy:.1f}%"))

        min_consec = int(hf.get("min_consecutive_div_years", 5))
        consec = _clean_num(row.get("consecutive_div_years"))
        if consec is None:
            items.append(_item("consecutive_div_years", "连红年数", "missing", None, f">={min_consec}年", "连红年数缺失"))
        elif int(consec) < min_consec:
            items.append(_item("consecutive_div_years", "连红年数", "fail", int(consec), f">={min_consec}年", f"连红<{min_consec}年"))
        else:
            items.append(_item("consecutive_div_years", "连红年数", "pass", int(consec), f">={min_consec}年"))

        max_pe = float(hf.get("max_pe_ttm", 25.0))
        pe = _clean_num(row.get("pe_ttm"))
        if pe is None:
            items.append(_item("pe_ttm", "PE(TTM)", "missing", None, f"0<{max_pe:.0f}", "PE缺失"))
        elif pe <= 0 or pe > max_pe:
            items.append(_item("pe_ttm", "PE(TTM)", "fail", round(pe, 2), f"0<{max_pe:.0f}", f"PE异常或>{max_pe:.0f}"))
        else:
            items.append(_item("pe_ttm", "PE(TTM)", "pass", round(pe, 2), f"0<{max_pe:.0f}"))

        max_p = float(hf.get("max_payout_ratio_pct", 95.0))
        payout = _clean_num(row.get("payout_ratio_pct"))
        if payout is None:
            items.append(_item("payout_ratio_pct", "财年派息率(%)", "missing", None, f"<={max_p:.0f}%", "派息率缺失"))
        elif payout > max_p:
            items.append(_item("payout_ratio_pct", "财年派息率(%)", "fail", round(payout, 2), f"<={max_p:.0f}%", f"派息率>{max_p:.0f}%"))
        else:
            items.append(_item("payout_ratio_pct", "财年派息率(%)", "pass", round(payout, 2), f"<={max_p:.0f}%"))

        min_roe = float(hf.get("min_roe_avg_3y_pct", 8.0))
        roe = self._pick_roe(row)
        if roe is None:
            items.append(_item("roe", "官方ROE(%)", "missing", None, f">={min_roe:.1f}%", "ROE缺失"))
        elif roe < min_roe:
            items.append(_item("roe", "官方ROE(%)", "fail", round(roe, 2), f">={min_roe:.1f}%", f"ROE<{min_roe:.1f}%"))
        else:
            items.append(_item("roe", "官方ROE(%)", "pass", round(roe, 2), f">={min_roe:.1f}%"))

        reasons = [it["reason"] for it in items if it["status"] != "pass" and it["reason"]]
        return all(it["status"] == "pass" for it in items), items, reasons

    def check_hard_filters(self, row: pd.Series) -> Tuple[bool, List[str]]:
        ok, _, reasons = self.check_hard_filters_detail(row)
        return ok, reasons

    def detect_red_flags(self, row: pd.Series) -> Tuple[List[str], List[str]]:
        """返回 (hard_flags, watch_notes)。厚现金垫/3年均值达标时单年CAPEX偏高仅作观察提示。"""
        flags: List[str] = []
        notes: List[str] = []
        is_fin = self._is_financial(row)

        dy = self._pick_dy(row)
        ext_y = float(self.red_flags.get("extreme_yield_warning_pct", 8.5))
        if dy is not None and dy > ext_y:
            flags.append(f"超高股息警示({dy:.1f}%)")

        payout = _clean_num(row.get("payout_ratio_pct"))
        max_p = float(self.red_flags.get("payout_overstretch_pct", 100.0))
        if payout is not None and payout > max_p:
            flags.append(f"派息透支({payout:.0f}%>{max_p:.0f}%)")

        yoy = _clean_num(row.get("profit_yoy_pct"))
        min_yoy = float(self.red_flags.get("profit_drop_yoy_pct", -20.0))
        if yoy is not None and yoy < min_yoy:
            flags.append(f"业绩下滑({yoy:.1f}%)")

        if not is_fin:
            fcf_1y = _clean_num(row.get("fcf_to_dividend"))
            fcf_3y = _clean_num(row.get("fcf_3y_to_div_3y"))
            cash_yrs = _clean_num(row.get("cash_to_div_years"))
            min_1y = float(self.red_flags.get("min_fcf_to_dividend", 0.8))
            min_3y = float(self.red_flags.get("fcf_3y_min_ratio", 1.0))
            safe_cash = float(self.red_flags.get("cash_cushion_safe_years", 2.0))
            has_cushion = cash_yrs is not None and cash_yrs >= safe_cash

            if fcf_3y is not None:
                if fcf_3y < min_3y and not has_cushion:
                    flags.append(f"3年FCF覆盖不足({fcf_3y:.2f}x)")
                elif fcf_3y < min_3y and has_cushion:
                    notes.append(f"3年FCF偏低({fcf_3y:.2f}x)但现金垫{cash_yrs:.1f}年")
                elif fcf_1y is not None and fcf_1y < min_1y:
                    notes.append(f"单年CAPEX偏高({fcf_1y:.2f}x)，3年均值{fcf_3y:.2f}x")
            elif fcf_1y is not None and fcf_1y < min_1y:
                if has_cushion:
                    notes.append(f"单年FCF偏低({fcf_1y:.2f}x)但现金垫{cash_yrs:.1f}年")
                else:
                    flags.append(f"FCF覆盖不足({fcf_1y:.2f}x)")

            debt = _clean_num(row.get("debt_ratio_pct"))
            max_d = float(self.red_flags.get("max_debt_ratio_non_fin_pct", 70.0))
            if debt is not None and debt > max_d:
                flags.append(f"高负债({debt:.1f}%)")

        return flags, notes

    @staticmethod
    def _weighted_avg(parts: List[Tuple[float, float]]) -> float:
        valid = [(w, v) for w, v in parts if v is not None and not np.isnan(v)]
        if not valid:
            return float("nan")
        return sum(w * v for w, v in valid) / sum(w for w, _ in valid)

    def _compute_row_scores(self, row: pd.Series, rf: float) -> Tuple[Dict[str, float], List[str], List[str]]:
        is_fin = self._is_financial(row)
        dy = self._pick_dy(row)
        s_yield = self._clip_score(min(dy - rf, 6.5), 1.0, 5.5) if dy is not None else float("nan")

        cagr = _clean_num(row.get("dps_cagr_5y_pct"))
        no_cut = _clean_num(row.get("dps_no_cut_ratio_5y"))
        s_stab = self._weighted_avg([
            (0.4, self._clip_score(row.get("consecutive_div_years"), 3.0, 12.0)),
            (0.3, self._clip_score(cagr, -5.0, 15.0) if cagr is not None else float("nan")),
            (0.3, float(np.clip(no_cut, 0.0, 100.0)) if no_cut is not None else float("nan")),
        ])

        roe = self._pick_roe(row)
        s_roe = self._clip_score(roe, 6.0, 18.0) if roe is not None else float("nan")

        if is_fin:
            payout = _clean_num(row.get("payout_ratio_pct"))
            s_p = (100.0 if 25.0 <= payout <= 40.0 else max(20.0, 100.0 - abs(payout - 32.5) * 1.6)) if payout is not None else float("nan")
            yoy = _clean_num(row.get("profit_yoy_pct"))
            s_g = self._clip_score(yoy, -10.0, 15.0) if yoy is not None else float("nan")
            s_fcf = self._weighted_avg([(0.5, s_roe), (0.3, s_p), (0.2, s_g)])
        else:
            fcf_ref = _clean_num(row.get("fcf_3y_to_div_3y"))
            if fcf_ref is None:
                fcf_ref = _clean_num(row.get("fcf_to_dividend"))
            s_fcf = self._clip_score(fcf_ref, 0.8, 2.0) if fcf_ref is not None else float("nan")

        dy_rk, pe_rk = _clean_num(row.get("dy_pct_rank_5y")), _clean_num(row.get("pe_pct_rank_5y"))
        val_parts: List[Tuple[float, float]] = []
        if dy_rk is not None:
            val_parts.append((0.6, float(np.clip(dy_rk, 0.0, 100.0))))
        if pe_rk is not None:
            val_parts.append((0.4, float(np.clip(100.0 - pe_rk, 0.0, 100.0))))
        if val_parts:
            s_val = self._weighted_avg(val_parts)
        else:
            pe = _clean_num(row.get("pe_ttm"))
            s_val = (self._clip_score(25.0 - pe, 0.0, 19.0) if pe > 0 else 20.0) if pe is not None else float("nan")

        dims = {"yield": s_yield, "stab": s_stab, "fcf": s_fcf, "val": s_val, "roe": s_roe}
        labels = {"yield": "利差", "stab": "稳定性", "fcf": "现金流", "val": "估值分位", "roe": "ROE"}
        valid_dims = [k for k, v in dims.items() if not np.isnan(v)]
        missing_dims = [labels[k] for k, v in dims.items() if np.isnan(v)]
        return dims, valid_dims, missing_dims

    def score_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df.copy()
        out = df.copy()
        rf = float(self.benchmark.get("cn_10y_bond_yield_pct", 1.5497))
        w_map = {
            "yield": float(self.weights.get("dividend_yield", 30)) / 100.0,
            "stab": float(self.weights.get("dividend_stability", 25)) / 100.0,
            "fcf": float(self.weights.get("cashflow_coverage", 20)) / 100.0,
            "val": float(self.weights.get("valuation_safety", 15)) / 100.0,
            "roe": float(self.weights.get("profitability_quality", 10)) / 100.0,
        }

        cols: Dict[str, List[Any]] = {
            k: [] for k in (
                "score", "score_yield", "score_stab", "score_fcf", "score_val", "score_roe",
                "red_flag_penalty", "score_valid_dims", "score_coverage", "score_missing_dims",
                "score_quality", "rule_version", "effective_target_yield_pct", "target_yield_source",
                "action_signal", "red_flag_count", "red_flags", "watch_notes",
                "universe_pass", "hard_filter_pass", "filter_missing_count", "filter_notes", "filter_checks_json",
            )
        }
        for _, row in out.iterrows():
            dims, valid_dims, missing_dims = self._compute_row_scores(row, rf)
            flags, w_notes = self.detect_red_flags(row)
            penalty = min(len(flags) * 8.0, 24.0)
            base_score = self._weighted_avg([(w_map[k], dims[k]) for k in valid_dims])
            total = round(float(np.clip(base_score - penalty, 0.0, 100.0)), 1) if not np.isnan(base_score) else np.nan
            n_valid = len(valid_dims)
            s_quality = "ok" if n_valid == 5 else ("partial" if n_valid > 0 else "missing")

            u_ok, u_items, u_rs = self.check_universe_detail(row)
            h_ok, h_items, h_rs = self.check_hard_filters_detail(row)
            all_items = u_items + h_items
            miss_cnt = sum(1 for it in all_items if it["status"] == "missing")
            target_buy, t_src = self.resolve_target_yield(row)
            dy = self._pick_dy(row)

            if dy is not None and target_buy is not None:
                if dy >= target_buy and len(flags) == 0 and u_ok:
                    signal = "击球区(可分批攒股)"
                elif dy >= target_buy:
                    signal = "高息带预警(先排雷)"
                elif dy >= target_buy * 0.85:
                    signal = "观察持有区"
                else:
                    signal = "股息率偏低(等待回调)"
            else:
                signal = "待补齐行情"

            cols["score"].append(total)
            for k in ("yield", "stab", "fcf", "val", "roe"):
                cols[f"score_{k}"].append(round(dims[k], 1) if not np.isnan(dims[k]) else np.nan)
            cols["red_flag_penalty"].append(round(penalty, 1))
            cols["score_valid_dims"].append(n_valid)
            cols["score_coverage"].append(f"{n_valid}/5")
            cols["score_missing_dims"].append("、".join(missing_dims) if missing_dims else "-")
            cols["score_quality"].append(s_quality)
            cols["rule_version"].append(RULE_VERSION)
            cols["effective_target_yield_pct"].append(target_buy)
            cols["target_yield_source"].append(t_src)
            cols["action_signal"].append(signal)
            cols["red_flag_count"].append(len(flags))
            cols["red_flags"].append("；".join(flags) if flags else "无明显红旗")
            cols["watch_notes"].append("；".join(w_notes) if w_notes else "-")
            cols["universe_pass"].append(u_ok)
            cols["hard_filter_pass"].append(h_ok)
            cols["filter_missing_count"].append(miss_cnt)
            cols["filter_notes"].append("；".join(u_rs + h_rs) if (u_rs + h_rs) else "通过全部硬筛选")
            cols["filter_checks_json"].append(json.dumps(all_items, ensure_ascii=False))

        for k, v in cols.items():
            out[k] = v
        tie_col = "dividend_yield_pct" if "dividend_yield_pct" in out.columns else ("dy_fy_pct" if "dy_fy_pct" in out.columns else None)
        sort_by = ["score", tie_col] if tie_col else ["score"]
        return out.sort_values(
            by=sort_by, ascending=[False] * len(sort_by), na_position="last"
        ).reset_index(drop=True)
