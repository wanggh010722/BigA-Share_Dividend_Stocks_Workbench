"""A 股红利数据采集统一入口：同花顺官方 Financial-API 主源 + AkShare 稳健回退引擎。"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.dividend_metrics import compute_dps_metrics, parse_cash_div_per_share, strip_code
from src.fuyao_client import FuyaoAuthError, get_api_key_and_source

logger = logging.getLogger(__name__)


def _parse_amount_yuan(text: Any) -> Optional[float]:
    """解析类似 '193.30亿' / '5123.4万' / '120000' 的金额字符串为元。"""
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return None
    s = str(text).strip().replace(",", "")
    if not s or s in ("--", "-", "nan", "None"):
        return None
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*(亿|万)?", s)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "亿":
        return val * 1e8
    if unit == "万":
        return val * 1e4
    return val


def _to_sina_symbol(code: str) -> str:
    c = strip_code(code)
    if c.startswith(("60", "68", "90")):
        return f"sh{c}"
    if c.startswith(("43", "83", "87", "92")):
        return f"bj{c}"
    return f"sz{c}"


def fetch_cn_10y_bond_yield() -> Optional[Tuple[float, str]]:
    """通过 AkShare 中债收益率曲线获取最新中国 10 年期国债收益率(%)及日期。"""
    try:
        import akshare as ak  # type: ignore

        start = (date.today() - timedelta(days=20)).strftime("%Y%m%d")
        df = ak.bond_zh_us_rate(start_date=start)
        if df is None or df.empty or "中国国债收益率10年" not in df.columns:
            return None
        valid = df.dropna(subset=["中国国债收益率10年"]).sort_values("日期")
        if valid.empty:
            return None
        last = valid.iloc[-1]
        return round(float(last["中国国债收益率10年"]), 4), str(last["日期"])[:10]
    except Exception as exc:
        logger.warning("自动更新 10Y 国债收益率失败，沿用配置值: %s", exc)
        return None


class AShareDividendFetcher:
    """基于 AkShare 免费开源接口的备用采集器（新浪实时行情 + 东财估值 + 同花顺分红 + 新浪财报）。"""

    source_name = "akshare"

    def __init__(self, pause_seconds: float = 0.2, max_retries: int = 3) -> None:
        self.pause_seconds = pause_seconds
        self.max_retries = max_retries
        try:
            import akshare as ak  # type: ignore

            self.ak = ak
        except ImportError as exc:
            raise ImportError("未检测到 akshare，请先运行: pip install -r requirements.txt") from exc

    def _call_with_retry(self, func, *args, **kwargs):
        last_err = None
        for attempt in range(1, self.max_retries + 1):
            try:
                return func(*args, **kwargs)
            except Exception as exc:
                last_err = exc
                logger.warning("接口 %s 第 %d 次调用失败: %s", func.__name__, attempt, str(exc)[:180])
                time.sleep(self.pause_seconds * attempt * 2)
        raise RuntimeError(f"接口 {func.__name__} 连续 {self.max_retries} 次失败: {last_err}")

    def fetch_all_a_spot(self) -> pd.DataFrame:
        """获取全 A 实时行情快照（优先新浪，回退东财）。"""
        try:
            raw = self._call_with_retry(self.ak.stock_zh_a_spot)
            df = raw.rename(columns={"代码": "raw_code", "名称": "name", "最新价": "price"}).copy()
            df["code"] = df["raw_code"].apply(strip_code)
            df["price"] = pd.to_numeric(df["price"], errors="coerce")
            for col in ("pe_ttm", "pb", "market_cap_billion"):
                df[col] = np.nan
            return df[["code", "name", "price", "pe_ttm", "pb", "market_cap_billion"]].drop_duplicates("code")
        except Exception as exc:
            logger.warning("新浪实时行情失败(%s)，尝试东方财富快照", str(exc)[:120])
            try:
                raw = self._call_with_retry(self.ak.stock_zh_a_spot_em)
                rename_map = {"代码": "code", "名称": "name", "最新价": "price", "市盈率-动态": "pe_ttm", "市净率": "pb", "总市值": "market_cap_yuan"}
                df = raw[[k for k in rename_map if k in raw.columns]].rename(columns=rename_map).copy()
                df["code"] = df["code"].apply(strip_code)
                for col in ("price", "pe_ttm", "pb", "market_cap_yuan"):
                    if col in df.columns:
                        df[col] = pd.to_numeric(df[col], errors="coerce")
                df["market_cap_billion"] = (df["market_cap_yuan"] / 1e8).round(2) if "market_cap_yuan" in df.columns else np.nan
                return df[["code", "name", "price", "pe_ttm", "pb", "market_cap_billion"]]
            except Exception as exc2:
                logger.warning("东方财富全A快照失败(%s)，回退代码表接口", str(exc2)[:120])
                try:
                    codes_df = self._call_with_retry(self.ak.stock_info_a_code_name)
                    codes_df["code"] = codes_df["code"].apply(strip_code)
                    for col in ("price", "pe_ttm", "pb", "market_cap_billion"):
                        codes_df[col] = np.nan
                    return codes_df[["code", "name", "price", "pe_ttm", "pb", "market_cap_billion"]].drop_duplicates("code")
                except Exception as exc3:
                    logger.warning("全A代码表也失败(%s)，将在个股层面逐股补齐", str(exc3)[:120])
                    return pd.DataFrame(columns=["code", "name", "price", "pe_ttm", "pb", "market_cap_billion"])

    def fetch_index_constituents(self, index_code: str = "000922") -> pd.DataFrame:
        raw = self._call_with_retry(self.ak.index_stock_cons_csindex, symbol=index_code)
        code_col = next((c for c in raw.columns if "成分券代码" in c), None) or next(
            (c for c in raw.columns if "代码" in c and "指数" not in c), None
        )
        name_col = next((c for c in raw.columns if "成分券名称" in c), None) or next(
            (c for c in raw.columns if "名称" in c and "指数" not in c and "英文" not in c), None
        )
        if not code_col:
            return pd.DataFrame(columns=["code", "name"])
        out = pd.DataFrame({"code": raw[code_col].apply(strip_code), "name": raw[name_col].astype(str) if name_col else ""})
        return out.drop_duplicates(subset=["code"]).reset_index(drop=True)

    def fetch_stock_valuation_latest(self, code: str) -> Dict[str, Any]:
        """获取个股最新交易日估值（收盘价、总市值亿元、PE_TTM、PB）。"""
        try:
            raw = self._call_with_retry(self.ak.stock_value_em, symbol=strip_code(code))
            if raw is None or raw.empty:
                return {}
            last = raw.sort_values("数据日期").iloc[-1]
            mcap = pd.to_numeric(last.get("总市值"), errors="coerce")
            return {
                "snapshot_date": str(last.get("数据日期"))[:10],
                "price": pd.to_numeric(last.get("当日收盘价"), errors="coerce"),
                "pe_ttm": pd.to_numeric(last.get("PE(TTM)"), errors="coerce"),
                "pb": pd.to_numeric(last.get("市净率"), errors="coerce"),
                "market_cap_billion": round(float(mcap) / 1e8, 2) if pd.notna(mcap) else np.nan,
            }
        except Exception as exc:
            logger.warning("获取 %s 东财估值失败: %s", code, str(exc)[:140])
            return {}

    def fetch_stock_dividend_history(self, code: str) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """获取历史现金分红明细，同时汇总最近完整归属年度的分红总额与合并股利支付率。"""
        pure = strip_code(code)
        raw = None
        for fn in (self.ak.stock_fhps_detail_ths, self.ak.stock_fhps_detail_em):
            try:
                raw = self._call_with_retry(fn, symbol=pure)
                if raw is not None and not raw.empty:
                    break
            except Exception as exc:
                logger.warning("分红接口 %s(%s) 失败: %s", fn.__name__, pure, str(exc)[:120])
        if raw is None or raw.empty:
            return pd.DataFrame(), {}

        rows = []
        annual_totals: Dict[int, float] = {}
        annual_payouts: Dict[int, float] = {}
        for _, r in raw.iterrows():
            rp = str(r.get("报告期", r.get("分红年度", "")))
            ym = re.search(r"(20\d{2}|19\d{2})", rp)
            report_year = ym.group(1) if ym else rp[:4]
            plan_desc = str(r.get("分红方案说明", r.get("现金分红-现金分红比例描述", "")))
            progress = str(r.get("方案进度", "")).strip()
            ex_date = str(r.get("A股除权除息日", r.get("除权除息日", ""))).strip()
            if ex_date.lower() in ("nat", "none", "nan", "--"):
                ex_date = ""

            cash_div = parse_cash_div_per_share(plan_desc)
            if cash_div is None and "现金分红-现金分红比例" in raw.columns:
                val = pd.to_numeric(r.get("现金分红-现金分红比例"), errors="coerce")
                cash_div = round(float(val) / 10.0, 4) if pd.notna(val) else None

            payout_val = pd.to_numeric(str(r.get("股利支付率", "")).replace("%", "").strip(), errors="coerce")
            total_yuan = _parse_amount_yuan(r.get("分红总额"))
            full_desc = f"{rp} {plan_desc}" + (f" [{progress}]" if progress else "")

            if cash_div is not None and cash_div > 0:
                if progress and any(k in progress for k in ("预案", "董事会", "未通过")):
                    continue
                if report_year.isdigit() and ex_date:
                    yr_i = int(report_year)
                    if total_yuan and total_yuan > 0:
                        annual_totals[yr_i] = annual_totals.get(yr_i, 0.0) + total_yuan
                    if pd.notna(payout_val) and payout_val > 0:
                        annual_payouts[yr_i] = annual_payouts.get(yr_i, 0.0) + float(payout_val)
                rows.append(
                    {
                        "code": pure,
                        "report_year": report_year,
                        "cash_div_per_share": cash_div,
                        "ex_dividend_date": ex_date,
                        "payout_ratio_pct": float(payout_val) if pd.notna(payout_val) else np.nan,
                        "plan_desc": full_desc,
                    }
                )

        # 合并最近完整归属年度的总分红额与派息率（防止只取季报或年报单笔）
        extra: Dict[str, Any] = {}
        ref_yr = date.today().year - 1
        cand_years = [y for y in sorted(annual_totals.keys(), reverse=True) if y <= ref_yr]
        if cand_years:
            best_yr = cand_years[0]
            extra["div_fy_year"] = best_yr
            extra["total_div_yuan_fy"] = annual_totals.get(best_yr)
            extra["payout_ratio_fy_pct"] = round(annual_payouts[best_yr], 2) if best_yr in annual_payouts else np.nan
        elif annual_payouts:
            y0 = max(annual_payouts.keys())
            extra["payout_ratio_fy_pct"] = round(annual_payouts[y0], 2)
        return pd.DataFrame(rows), extra

    def fetch_stock_financials(self, code: str, total_div_yuan_fy: Optional[float], is_financial: bool) -> Dict[str, Any]:
        """提取完整年报 ROE / 近3年平均 ROE、最新季报净利润同比、资产负债率及非金融 FCF 覆盖率。"""
        pure = strip_code(code)
        out = {"roe_pct": np.nan, "roe_avg_3y_pct": np.nan, "profit_yoy_pct": np.nan, "debt_ratio_pct": np.nan, "fcf_to_dividend": np.nan}
        try:
            fi = self._call_with_retry(self.ak.stock_financial_analysis_indicator, symbol=pure, start_year=str(date.today().year - 3))
            if fi is not None and not fi.empty:
                fi = fi.copy()
                fi["_dt"] = pd.to_datetime(fi["日期"], errors="coerce")
                fi = fi.dropna(subset=["_dt"]).sort_values("_dt", ascending=False)
                # 严格用 12-31 年报计算 ROE（防止季报未年化 ROE 失真）
                ann = fi[fi["_dt"].dt.month == 12]
                roe_col = "加权净资产收益率(%)" if "加权净资产收益率(%)" in fi.columns else "净资产收益率(%)"
                if not ann.empty and roe_col in ann.columns:
                    roe_vals = pd.to_numeric(ann[roe_col], errors="coerce").dropna()
                    if not roe_vals.empty:
                        out["roe_pct"] = round(float(roe_vals.iloc[0]), 2)
                        out["roe_avg_3y_pct"] = round(float(roe_vals.head(3).mean()), 2)
                if "净利润增长率(%)" in fi.columns:
                    yoy_vals = pd.to_numeric(fi["净利润增长率(%)"], errors="coerce").dropna()
                    if not yoy_vals.empty:
                        out["profit_yoy_pct"] = round(float(yoy_vals.iloc[0]), 2)
                if "资产负债率(%)" in fi.columns:
                    debt_vals = pd.to_numeric(fi["资产负债率(%)"], errors="coerce").dropna()
                    if not debt_vals.empty:
                        out["debt_ratio_pct"] = round(float(debt_vals.iloc[0]), 2)
        except Exception as exc:
            logger.warning("获取 %s 财务指标失败: %s", pure, str(exc)[:140])

        if not is_financial and total_div_yuan_fy and total_div_yuan_fy > 0:
            try:
                cf = self._call_with_retry(self.ak.stock_financial_report_sina, stock=_to_sina_symbol(pure), symbol="现金流量表")
                if cf is not None and not cf.empty:
                    ann_cf = cf[cf["报告日"].astype(str).str.endswith("1231")].sort_values("报告日", ascending=False)
                    if not ann_cf.empty:
                        row = ann_cf.iloc[0]
                        ocf = pd.to_numeric(row.get("经营活动产生的现金流量净额"), errors="coerce")
                        capex = pd.to_numeric(row.get("购建固定资产、无形资产和其他长期资产所支付的现金"), errors="coerce")
                        capex_val = float(capex) if pd.notna(capex) else 0.0
                        if pd.notna(ocf):
                            fcf = float(ocf) - abs(capex_val)
                            out["fcf_to_dividend"] = round(fcf / float(total_div_yuan_fy), 2)
            except Exception as exc:
                logger.warning("获取 %s 现金流量表失败: %s", pure, str(exc)[:140])
        return out

    def enrich_snapshots_with_dividends(
        self,
        spot_df: pd.DataFrame,
        target_codes: Iterable[str],
        sector_map: Optional[Dict[str, str]] = None,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        code_set = [strip_code(c) for c in dict.fromkeys(target_codes)]
        spot_map = {}
        if not spot_df.empty:
            for _, r in spot_df.iterrows():
                spot_map[strip_code(r["code"])] = r.to_dict()

        all_divs: List[pd.DataFrame] = []
        rows: List[Dict[str, Any]] = []
        today = date.today()
        total = len(code_set)
        for idx, code in enumerate(code_set, start=1):
            base = spot_map.get(code, {})
            val = self.fetch_stock_valuation_latest(code)
            price = val.get("price") if pd.notna(val.get("price", np.nan)) else base.get("price")
            if pd.isna(price):
                try:
                    d_start = (today - timedelta(days=15)).strftime("%Y%m%d")
                    kdf = self._call_with_retry(self.ak.stock_zh_a_daily, symbol=_to_sina_symbol(code), start_date=d_start, end_date=today.strftime("%Y%m%d"))
                    if kdf is not None and not kdf.empty:
                        price = pd.to_numeric(kdf.iloc[-1].get("close"), errors="coerce")
                except Exception as exc:
                    logger.warning("日线价格兜底失败 %s: %s", code, str(exc)[:100])
            pe_ttm = val.get("pe_ttm") if pd.notna(val.get("pe_ttm", np.nan)) else base.get("pe_ttm")
            pb = val.get("pb") if pd.notna(val.get("pb", np.nan)) else base.get("pb")
            mcap = val.get("market_cap_billion") if pd.notna(val.get("market_cap_billion", np.nan)) else base.get("market_cap_billion")

            hist, extra = self.fetch_stock_dividend_history(code)
            if not hist.empty:
                all_divs.append(hist)
            div_m = compute_dps_metrics(hist, price, as_of=today)
            payout = extra.get("payout_ratio_fy_pct")
            if payout is None or (isinstance(payout, float) and np.isnan(payout)):
                payout = div_m["payout_ratio_pct"]

            sector = (sector_map or {}).get(code, "")
            is_fin = any(k in sector for k in ("银行", "保险", "金融")) or str(base.get("name", "")).endswith(("银行", "保险"))
            fin = self.fetch_stock_financials(code, extra.get("total_div_yuan_fy"), is_financial=is_fin)

            if idx % 10 == 0 or idx == total:
                logger.info("AkShare 采集进度: %d/%d", idx, total)

            rows.append(
                {
                    "code": code,
                    "name": base.get("name") or code,
                    "price": round(float(price), 2) if pd.notna(price) else np.nan,
                    "pe_ttm": round(float(pe_ttm), 2) if pd.notna(pe_ttm) else np.nan,
                    "pb": round(float(pb), 2) if pd.notna(pb) else np.nan,
                    "market_cap_billion": round(float(mcap), 2) if pd.notna(mcap) else np.nan,
                    "dividend_yield_pct": div_m["dividend_yield_pct"],
                    "dps_ttm": div_m["dps_ttm"],
                    "dividend_basis": f"{div_m['dividend_basis']}(AkShare)",
                    "roe_pct": fin["roe_pct"],
                    "roe_avg_3y_pct": fin["roe_avg_3y_pct"],
                    "profit_yoy_pct": fin["profit_yoy_pct"],
                    "debt_ratio_pct": fin["debt_ratio_pct"],
                    "payout_ratio_pct": round(float(payout), 2) if pd.notna(payout) else np.nan,
                    "fcf_to_dividend": fin["fcf_to_dividend"],
                    "consecutive_div_years": div_m["consecutive_div_years"],
                    "list_date": "",
                    "data_source": "akshare",
                    "mcap_basis": "东财真实总市值" if pd.notna(mcap) else "缺失",
                }
            )
            if self.pause_seconds > 0:
                time.sleep(self.pause_seconds)

        div_all_df = pd.concat(all_divs, ignore_index=True) if all_divs else pd.DataFrame()
        return pd.DataFrame(rows), div_all_df


def create_fetcher(preferred: str = "auto", db: Optional[Any] = None) -> Tuple[Any, str]:
    """根据配置与 API Key 状态创建采集器，返回 (fetcher, status_note)。"""
    mode = (preferred or "auto").strip().lower()
    key, key_src = get_api_key_and_source()
    if mode == "fuyao":
        if not key:
            raise FuyaoAuthError(
                "当前指定数据源为 fuyao，但未配置 HITHINK_FINANCE_API_KEY。"
                "请前往 https://fuyao.aicubes.cn/admin/ 免费获取 API Key 后写入环境变量或项目 .env.local。"
            )
        from src.data_fetcher_fuyao import FuyaoDividendFetcher

        return FuyaoDividendFetcher(db=db), f"同花顺官方 Financial-API（凭据来源：{key_src}）"

    if mode == "auto" and key:
        from src.data_fetcher_fuyao import FuyaoDividendFetcher

        return FuyaoDividendFetcher(db=db), f"同花顺官方 Financial-API（凭据来源：{key_src}）"

    note = "AkShare 备用源（尚未配置 HITHINK_FINANCE_API_KEY，配置后自动切换同花顺官方源）" if mode == "auto" else "AkShare 免费源（手动指定）"
    return AShareDividendFetcher(), note
