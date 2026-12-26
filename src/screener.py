"""A 股攒股收息 V2 五维打分、动态利差目标买点、硬筛选核验与排雷引擎。"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.dividend_metrics import parse_date_safe

FIN_KEYWORDS = ("银行", "保险", "金融", "证券", "信托", "农商行", "城商行")


class DividendScreener:
    """V2 打分与排雷引擎（可复算分项 + 平滑单年 CAPEX 误杀 + 5年估值分位）。"""

    def __init__(self, rules: Dict[str, Any]) -> None:
        self.rules = rules
        self.universe = rules.get("universe", {})
        self.hard_filters = rules.get("hard_filters", {})
        self.weights = rules.get("scoring_weights", {})
        self.red_flags = rules.get("red_flags", {})
        self.benchmark = rules.get("benchmark", {})
        self.sector_spreads = rules.get("sector_target_spreads", {})

    @staticmethod
    def _clip_score(val: float, low: float, high: float) -> float:
        if val is None or pd.isna(val):
            return 50.0
        if high == low:
            return 50.0
        return float(np.clip((float(val) - low) / (high - low), 0.0, 1.0) * 100.0)

    @staticmethod
    def _is_financial(row: pd.Series) -> bool:
        txt = f"{row.get('sector', '')} {row.get('name', '')}"
        return any(k in txt for k in FIN_KEYWORDS)

    @staticmethod
    def _pick_roe(row: pd.Series) -> Optional[float]:
        for k in ("official_roe_avg_3y_pct", "official_roe_pct", "roe_avg_3y_pct", "roe_pct"):
            v = row.get(k)
            if v is not None and pd.notna(v):
                return float(v)
        return None

    def resolve_target_yield(self, row: pd.Series) -> Tuple[Optional[float], str]:
        """手动填写 target_yield_buy_pct 优先，否则按 10Y 国债收益率 + 行业目标利差动态计算。"""
        manual = row.get("target_yield_buy_pct")
        if manual is not None and pd.notna(manual) and str(manual).strip() != "":
            try:
                return round(float(manual), 2), "手动覆盖"
            except (TypeError, ValueError):
                pass
        rf = float(self.benchmark.get("cn_10y_bond_yield_pct", 1.5497))
        sector = str(row.get("sector", ""))
        spread = self.sector_spreads.get(sector, self.benchmark.get("target_spread_buy_pct", 2.5))
        return round(rf + float(spread), 2), "动态利差锚"

    def check_universe(self, row: pd.Series, as_of: date | None = None) -> Tuple[bool, List[str]]:
        today = as_of or date.today()
        reasons: List[str] = []
        name = str(row.get("name", ""))
        if self.universe.get("exclude_st", True) and ("ST" in name.upper() or "退" in name):
            reasons.append("ST/退市警示")
        min_years = float(self.universe.get("exclude_new_stock_years", 3))
        list_dt = parse_date_safe(row.get("list_date"))
        if list_dt is not None and (today - list_dt).days < min_years * 365.25:
            reasons.append(f"上市不足{int(min_years)}年")
        min_mcap = float(self.universe.get("min_market_cap_billion", 100))
        mcap = row.get("market_cap_billion")
        if pd.notna(mcap) and float(mcap) < min_mcap:
            reasons.append(f"市值<{min_mcap:.0f}亿")
        return len(reasons) == 0, reasons

    def check_hard_filters(self, row: pd.Series) -> Tuple[bool, List[str]]:
        reasons: List[str] = []
        hf = self.hard_filters
        dy = row.get("dy_fy_pct")
        if dy is None or pd.isna(dy):
            dy = row.get("dividend_yield_pct")
        if pd.notna(dy) and float(dy) < float(hf.get("min_dividend_yield_pct", 3.5)):
            reasons.append(f"股息率<{float(hf.get('min_dividend_yield_pct', 3.5)):.1f}%")
        consec = row.get("consecutive_div_years")
        if pd.notna(consec) and int(consec) < int(hf.get("min_consecutive_div_years", 5)):
            reasons.append(f"连红<{int(hf.get('min_consecutive_div_years', 5))}年")
        pe = row.get("pe_ttm")
        max_pe = float(hf.get("max_pe_ttm", 25.0))
        if pd.notna(pe) and (float(pe) <= 0 or float(pe) > max_pe):
            reasons.append(f"PE异常或>{max_pe:.0f}")
        payout = row.get("payout_ratio_pct")
        max_p = float(hf.get("max_payout_ratio_pct", 95.0))
        if pd.notna(payout) and float(payout) > max_p:
            reasons.append(f"派息率>{max_p:.0f}%")
        roe = self._pick_roe(row)
        min_roe = float(hf.get("min_roe_avg_3y_pct", 8.0))
        if roe is not None and roe < min_roe:
            reasons.append(f"ROE<{min_roe:.1f}%")
        return len(reasons) == 0, reasons

    def detect_red_flags(self, row: pd.Series) -> Tuple[List[str], List[str]]:
        """返回 (hard_flags, watch_notes)。厚现金垫/3年均值达标时单年CAPEX偏高仅作观察提示。"""
        flags: List[str] = []
        notes: List[str] = []
        is_fin = self._is_financial(row)

        dy = row.get("dy_fy_pct")
        if dy is None or pd.isna(dy):
            dy = row.get("dividend_yield_pct")
        ext_y = float(self.red_flags.get("extreme_yield_warning_pct", 8.5))
        if pd.notna(dy) and float(dy) > ext_y:
            flags.append(f"超高股息警示({float(dy):.1f}%)")

        payout = row.get("payout_ratio_pct")
        max_p = float(self.red_flags.get("payout_overstretch_pct", 100.0))
        if pd.notna(payout) and float(payout) > max_p:
            flags.append(f"派息透支({float(payout):.0f}%>{max_p:.0f}%)")

        yoy = row.get("profit_yoy_pct")
        min_yoy = float(self.red_flags.get("profit_drop_yoy_pct", -20.0))
        if pd.notna(yoy) and float(yoy) < min_yoy:
            flags.append(f"业绩下滑({float(yoy):.1f}%)")

        if not is_fin:
            fcf_1y = row.get("fcf_to_dividend")
            fcf_3y = row.get("fcf_3y_to_div_3y")
            cash_yrs = row.get("cash_to_div_years")
            min_1y = float(self.red_flags.get("min_fcf_to_dividend", 0.8))
            min_3y = float(self.red_flags.get("fcf_3y_min_ratio", 1.0))
            safe_cash = float(self.red_flags.get("cash_cushion_safe_years", 2.0))
            has_cushion = pd.notna(cash_yrs) and float(cash_yrs) >= safe_cash

            if pd.notna(fcf_3y):
                if float(fcf_3y) < min_3y and not has_cushion:
                    flags.append(f"3年FCF覆盖不足({float(fcf_3y):.2f}x)")
                elif float(fcf_3y) < min_3y and has_cushion:
                    notes.append(f"3年FCF偏低({float(fcf_3y):.2f}x)但现金垫{float(cash_yrs):.1f}年")
                elif pd.notna(fcf_1y) and float(fcf_1y) < min_1y:
                    notes.append(f"单年CAPEX偏高({float(fcf_1y):.2f}x)，3年均值{float(fcf_3y):.2f}x")
            elif pd.notna(fcf_1y) and float(fcf_1y) < min_1y:
                if has_cushion:
                    notes.append(f"单年FCF偏低({float(fcf_1y):.2f}x)但现金垫{float(cash_yrs):.1f}年")
                else:
                    flags.append(f"FCF覆盖不足({float(fcf_1y):.2f}x)")

            debt = row.get("debt_ratio_pct")
            max_d = float(self.red_flags.get("max_debt_ratio_non_fin_pct", 70.0))
            if pd.notna(debt) and float(debt) > max_d:
                flags.append(f"高负债({float(debt):.1f}%)")

        return flags, notes

    def score_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df.copy()

        out = df.copy()
        rf = float(self.benchmark.get("cn_10y_bond_yield_pct", 1.5497))
        w_y = float(self.weights.get("dividend_yield", 30)) / 100.0
        w_s = float(self.weights.get("dividend_stability", 25)) / 100.0
        w_f = float(self.weights.get("cashflow_coverage", 20)) / 100.0
        w_v = float(self.weights.get("valuation_safety", 15)) / 100.0
        w_r = float(self.weights.get("profitability_quality", 10)) / 100.0

        scores, signals, flag_texts, watch_texts, flag_counts = [], [], [], [], []
        univ_pass, hf_pass, filter_notes = [], [], []
        sc_y, sc_s, sc_f, sc_v, sc_r, sc_p = [], [], [], [], [], []
        eff_targets, target_sources = [], []

        for _, row in out.iterrows():
            is_fin = self._is_financial(row)
            dy = row.get("dy_fy_pct")
            if dy is None or pd.isna(dy):
                dy = row.get("dividend_yield_pct", np.nan)
            spread = float(dy) - rf if pd.notna(dy) else np.nan
            s_yield = self._clip_score(min(spread, 6.5) if pd.notna(spread) else np.nan, 1.0, 5.5)

            # 分红稳定性 = 连红年数(40%) + 5年DPS复合增速(30%) + 5年不降息比例(30%)
            stab_parts: List[Tuple[float, float]] = [(0.4, self._clip_score(row.get("consecutive_div_years", np.nan), 3.0, 12.0))]
            cagr = row.get("dps_cagr_5y_pct")
            if cagr is not None and pd.notna(cagr):
                stab_parts.append((0.3, self._clip_score(cagr, -5.0, 15.0)))
            no_cut = row.get("dps_no_cut_ratio_5y")
            if no_cut is not None and pd.notna(no_cut):
                stab_parts.append((0.3, float(np.clip(float(no_cut), 0.0, 100.0))))
            w_sum = sum(w for w, _ in stab_parts)
            s_stab = sum(w * v for w, v in stab_parts) / w_sum

            roe = self._pick_roe(row)
            s_roe = self._clip_score(roe if roe is not None else np.nan, 6.0, 18.0)

            if is_fin:
                payout = row.get("payout_ratio_pct", np.nan)
                s_p = (100.0 if 25.0 <= float(payout) <= 40.0 else max(20.0, 100.0 - abs(float(payout) - 32.5) * 1.6)) if pd.notna(payout) else 50.0
                s_g = self._clip_score(row.get("profit_yoy_pct", np.nan), -10.0, 15.0)
                s_fcf = 0.5 * s_roe + 0.3 * s_p + 0.2 * s_g
            else:
                fcf_ref = row.get("fcf_3y_to_div_3y")
                if fcf_ref is None or pd.isna(fcf_ref):
                    fcf_ref = row.get("fcf_to_dividend", np.nan)
                s_fcf = self._clip_score(fcf_ref, 0.8, 2.0)

            # 估值安全边际：优先 5 年历史股息率分位(60%) + PE分位(40%)
            dy_rk, pe_rk = row.get("dy_pct_rank_5y"), row.get("pe_pct_rank_5y")
            val_parts: List[Tuple[float, float]] = []
            if dy_rk is not None and pd.notna(dy_rk):
                val_parts.append((0.6, float(np.clip(float(dy_rk), 0.0, 100.0))))
            if pe_rk is not None and pd.notna(pe_rk):
                val_parts.append((0.4, float(np.clip(100.0 - float(pe_rk), 0.0, 100.0))))
            if val_parts:
                s_val = sum(w * v for w, v in val_parts) / sum(w for w, _ in val_parts)
            else:
                pe = row.get("pe_ttm", np.nan)
                s_val = self._clip_score(25.0 - float(pe), 0.0, 19.0) if (pd.notna(pe) and float(pe) > 0) else (20.0 if pd.notna(pe) else 50.0)

            flags, w_notes = self.detect_red_flags(row)
            penalty = min(len(flags) * 8.0, 24.0)
            total = round(float(np.clip(s_yield * w_y + s_stab * w_s + s_fcf * w_f + s_val * w_v + s_roe * w_r - penalty, 0.0, 100.0)), 1)

            u_ok, u_rs = self.check_universe(row)
            h_ok, h_rs = self.check_hard_filters(row)
            target_buy, t_src = self.resolve_target_yield(row)

            if pd.notna(dy) and target_buy is not None:
                if float(dy) >= target_buy and len(flags) == 0 and u_ok:
                    signal = "击球区(可分批攒股)"
                elif float(dy) >= target_buy:
                    signal = "高息带预警(先排雷)"
                elif float(dy) >= target_buy * 0.85:
                    signal = "观察持有区"
                else:
                    signal = "股息率偏低(等待回调)"
            else:
                signal = "待补齐行情"

            scores.append(total)
            sc_y.append(round(s_yield, 1))
            sc_s.append(round(s_stab, 1))
            sc_f.append(round(s_fcf, 1))
            sc_v.append(round(s_val, 1))
            sc_r.append(round(s_roe, 1))
            sc_p.append(round(penalty, 1))
            signals.append(signal)
            flag_texts.append("；".join(flags) if flags else "无明显红旗")
            watch_texts.append("；".join(w_notes) if w_notes else "-")
            flag_counts.append(len(flags))
            univ_pass.append(u_ok)
            hf_pass.append(h_ok)
            filter_notes.append("；".join(u_rs + h_rs) if (u_rs + h_rs) else "通过全部硬筛选")
            eff_targets.append(target_buy)
            target_sources.append(t_src)

        out["score"] = scores
        out["score_yield"] = sc_y
        out["score_stab"] = sc_s
        out["score_fcf"] = sc_f
        out["score_val"] = sc_v
        out["score_roe"] = sc_r
        out["red_flag_penalty"] = sc_p
        out["effective_target_yield_pct"] = eff_targets
        out["target_yield_source"] = target_sources
        out["action_signal"] = signals
        out["red_flag_count"] = flag_counts
        out["red_flags"] = flag_texts
        out["watch_notes"] = watch_texts
        out["universe_pass"] = univ_pass
        out["hard_filter_pass"] = hf_pass
        out["filter_notes"] = filter_notes
        return out.sort_values(by=["score", "dividend_yield_pct"], ascending=[False, False]).reset_index(drop=True)
