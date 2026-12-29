"""基于同花顺官方 Financial-API（扶摇）的 V2 红利数据采集器。

V2 升级要点：
- 双轨分红：优先用同花顺分红明细补齐真实归属财年（消除 1.5 年叠期），扶摇除权事件流作对照与兜底。
- 官方 ROE：按 (code, fiscal_year) 增量拉取并永久缓存扶摇 `financials/indicators` 的加权 ROE 与扣非 ROE。
- 财务深度：近 4 年三大报表缓存 + 近 3 年累计 FCF/分红覆盖 + 账面货币资金安全垫 + 报告期与营收同比。
- 估值分位：增量缓存近 5 年不复权日 K，计算无前瞻偏差的 5 年股息率分位与 PE 分位。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.data_history import (
    compute_multi_window_metrics,
    fetch_ths_dividend_records,
    sync_official_indicators,
    sync_price_history_batch,
)
from src.database import DividendDB
from src.db_cache import upsert_financial_annual
from src.dividend_metrics import (
    compute_dual_track_dividends,
    ms_to_cst_date,
    strip_code,
    to_thscode,
)
from src.fuyao_client import FuyaoClient, FuyaoDailyLimitError

logger = logging.getLogger(__name__)
FIN_KEYWORDS = ("银行", "保险", "金融", "证券", "信托", "农商行", "城商行")


def _to_float(val: Any) -> Optional[float]:
    try:
        return None if val is None or pd.isna(val) else float(val)
    except (TypeError, ValueError):
        return None


def _compute_q_yoy(q_rows: List[Dict[str, Any]], field: str) -> Tuple[Optional[float], str]:
    if not q_rows:
        return None, ""
    latest = q_rows[0]
    y_cur, p_cur = latest.get("fiscal_year"), latest.get("fiscal_period")
    label = f"{y_cur}{p_cur}" if y_cur and p_cur else ""
    v_cur = _to_float(latest.get(field))
    if v_cur is None or not y_cur or not p_cur:
        return None, label
    for row in q_rows[1:]:
        if row.get("fiscal_year") == int(y_cur) - 1 and row.get("fiscal_period") == p_cur:
            v_prev = _to_float(row.get(field))
            if v_prev is not None and abs(v_prev) > 1e-6:
                return round((v_cur - v_prev) / abs(v_prev) * 100.0, 2), label
    return None, label


class FuyaoDividendFetcher:
    """同花顺官方 Financial-API V2 主采集器。"""

    source_name = "fuyao"

    def __init__(self, client: Optional[FuyaoClient] = None, db: Optional[DividendDB] = None) -> None:
        self.client = client or FuyaoClient()
        self.db = db
        self.last_run_stats: Dict[str, Any] = {}

    def fetch_all_a_spot(self) -> pd.DataFrame:
        tickers = self.client.fetch_tickers_list(asset_type="a-share", page_size=2000)
        if not tickers:
            return pd.DataFrame(columns=["code", "thscode", "name", "list_date", "price", "pe_ttm", "pb", "market_cap_billion"])
        df = pd.DataFrame(tickers).rename(columns={"ticker": "code"})
        df["code"] = df["code"].astype(str).str.zfill(6)
        for col in ("price", "pe_ttm", "pb", "market_cap_billion"):
            df[col] = np.nan
        return df[["code", "thscode", "name", "list_date", "price", "pe_ttm", "pb", "market_cap_billion"]]

    def fetch_index_constituents(self, index_code: str = "000922") -> pd.DataFrame:
        raw_code = str(index_code).strip().upper()
        candidates = [raw_code] if "." in raw_code else [f"{raw_code}.SH", f"{raw_code}.CSI", f"{raw_code}.SZ"]
        last_err: Optional[Exception] = None
        for thsc in candidates:
            try:
                items = self.client.fetch_index_constituents(thsc)
                if items:
                    out = pd.DataFrame(items)
                    out["code"] = out["ticker"].apply(strip_code)
                    return out[["code", "name"]].drop_duplicates(subset=["code"]).reset_index(drop=True)
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"扶摇接口暂未返回指数 {index_code} 成分股: {last_err}")

    def fetch_fuyao_adj_events(self, code: str) -> pd.DataFrame:
        thsc, pure = to_thscode(code), strip_code(code)
        items = self.client.fetch_adjustment_factors(thsc)
        rows = []
        for it in items:
            dps = _to_float(it.get("dividend_per_share"))
            ex_dt = ms_to_cst_date(it.get("ex_date_ms"))
            if dps is None or dps <= 0 or ex_dt is None:
                continue
            bonus = _to_float(it.get("per_share_bonus")) or 0.0
            plan = f"每股派{dps:.4f}元(税前)" + (f" 送{bonus:.2f}" if bonus > 0 else "")
            rows.append({
                "code": pure, "report_year": str(ex_dt.year), "cash_div_per_share": round(dps, 4),
                "ex_dividend_date": ex_dt.strftime("%Y-%m-%d"), "payout_ratio_pct": np.nan,
                "total_div_yuan": np.nan, "plan_desc": f"{plan} [除权年份口径]",
            })
        return pd.DataFrame(rows)

    def enrich_snapshots_with_dividends(
        self,
        spot_df: pd.DataFrame,
        target_codes: Iterable[str],
        sector_map: Optional[Dict[str, str]] = None,
        history_codes: Optional[Iterable[str]] = None,
        as_of: Optional[date] = None,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        today = as_of or date.today()
        codes = [strip_code(c) for c in dict.fromkeys(target_codes)]
        thscodes = [to_thscode(c) for c in codes]
        hist_set = {strip_code(c) for c in (history_codes if history_codes is not None else codes)}

        meta_map: Dict[str, Dict[str, Any]] = {}
        if not spot_df.empty:
            for _, r in spot_df.iterrows():
                meta_map[strip_code(r["code"])] = {
                    "name": r.get("name"), "list_date": r.get("list_date"),
                    "market_cap_billion": r.get("market_cap_billion"),
                }

        px_items, max_ts = self.client.fetch_prices_snapshot_with_ts(thscodes)
        trade_dt = ms_to_cst_date(max_ts) or today
        trade_date_str = trade_dt.strftime("%Y-%m-%d")
        px_map = {strip_code(it.get("ticker", "")): it for it in px_items}
        val_map = {strip_code(it.get("ticker", "")): it for it in self.client.fetch_valuations_snapshot(thscodes)}

        # 批量拉取近 4 年年报 + 近 5 期季报
        inc_ann = self.client.fetch_financial_batch("income-statements", thscodes, period="annual", limit=4)
        bs_ann = self.client.fetch_financial_batch("balance-sheets", thscodes, period="annual", limit=4)
        cf_ann = self.client.fetch_financial_batch("cash-flow-statements", thscodes, period="annual", limit=4)
        inc_q = self.client.fetch_financial_batch("income-statements", thscodes, period="quarterly", limit=5)
        bs_q = self.client.fetch_financial_batch("balance-sheets", thscodes, period="quarterly", limit=2)

        # 增量同步官方年报加权 ROE / 扣非 ROE（仅对历史缓存缺失的年份调用，优先核心池）
        ann_years = sorted({int(r["fiscal_year"]) for lst in inc_ann.values() for r in lst[:3] if r.get("fiscal_year")}, reverse=True)[:3]
        ind_map: Dict[Tuple[str, int], Dict[str, Optional[float]]] = {}
        if ann_years:
            try:
                ind_map = sync_official_indicators(self.client, self.db, [c for c in codes if c in hist_set], ann_years)
            except FuyaoDailyLimitError as exc:
                logger.warning("官方指标补齐时触及日限额，保留已缓存部分: %s", exc)

        # 批量增量同步近 5 年不复权日 K 与前复权含息日 K（每次 10 只）
        px_none_map: Dict[str, pd.DataFrame] = {}
        px_fwd_map: Dict[str, pd.DataFrame] = {}
        if self.db and hist_set:
            h_codes = [c for c in codes if c in hist_set]
            try:
                px_none_map = sync_price_history_batch(self.client, self.db, h_codes, years=5, adjust="none", as_of=trade_dt)
                px_fwd_map = sync_price_history_batch(self.client, self.db, h_codes, years=5, adjust="forward", as_of=trade_dt)
            except Exception as exc:
                logger.warning("批量同步日 K 失败: %s", exc)

        all_divs: List[pd.DataFrame] = []
        annual_cache_rows: List[Dict[str, Any]] = []
        rows: List[Dict[str, Any]] = []
        stale_div_codes: List[str] = []
        fallback_div_codes: List[str] = []
        fetch_errors: List[str] = []
        updated_div_codes: List[str] = []

        for code, thsc in zip(codes, thscodes):
            px_it, val_it, meta = px_map.get(code, {}), val_map.get(code, {}), meta_map.get(code, {})
            price = _to_float(px_it.get("last_price"))
            pe_ttm, pb = _to_float(val_it.get("pe_ttm")), _to_float(val_it.get("pb_mrq"))
            ps_ttm, pcf_ttm = _to_float(val_it.get("ps_ttm")), _to_float(val_it.get("pcf_ttm"))
            name = val_it.get("name") or meta.get("name") or code
            sector = (sector_map or {}).get(code, "")
            is_fin = any(k in sector for k in FIN_KEYWORDS) or any(k in str(name) for k in FIN_KEYWORDS)

            # 双轨分红：优先同花顺真实归属期明细，缺失回退扶摇除权事件，再失败则保留本地 last-good 缓存
            hist_df, has_true_yr = fetch_ths_dividend_records(code)
            if not has_true_yr:
                try:
                    hist_df = self.fetch_fuyao_adj_events(code)
                    if not hist_df.empty:
                        fallback_div_codes.append(code)
                except Exception as exc:
                    msg = f"除权分红失败({code}): {type(exc).__name__}"
                    logger.warning("扶摇获取 %s 除权分红失败: %s", thsc, exc)
                    fetch_errors.append(msg)
                    hist_df = pd.DataFrame()
            if not hist_df.empty:
                all_divs.append(hist_df)
                updated_div_codes.append(code)
            elif self.db is not None:
                cached_div = self.db.read_dividend_history(code)
                if not cached_div.empty:
                    hist_df = cached_div
                    has_true_yr = True
                    stale_div_codes.append(code)
            dm = compute_dual_track_dividends(hist_df, price, as_of=today, has_true_report_year=has_true_yr)

            # 三大报表整理与缓存
            ia_list, ba_list, ca_list = inc_ann.get(thsc, []), bs_ann.get(thsc, []), cf_ann.get(thsc, [])
            bs_by_yr = {int(r["fiscal_year"]): r for r in ba_list if r.get("fiscal_year")}
            cf_by_yr = {int(r["fiscal_year"]): r for r in ca_list if r.get("fiscal_year")}
            eq_by_yr = {yr: _to_float(r.get("holder_equity_total")) for yr, r in bs_by_yr.items()}
            annual_eps_map: Dict[int, float] = {}
            computed_roes: List[float] = []
            off_roes: List[float] = []
            off_ded_roes: List[float] = []

            for r in ia_list:
                yr = r.get("fiscal_year")
                if not yr:
                    continue
                yr_i = int(yr)
                inc_v = _to_float(r.get("operating_income"))
                np_v = _to_float(r.get("parent_holder_net_profit"))
                eps_v = _to_float(r.get("basic_eps"))
                if eps_v is not None and eps_v > 0:
                    annual_eps_map[yr_i] = eps_v
                bs_r, cf_r = bs_by_yr.get(yr_i, {}), cf_by_yr.get(yr_i, {})
                ocf_v = _to_float(cf_r.get("act_cash_flow_net"))
                capex_v = abs(_to_float(cf_r.get("pay_fixed_assets_etc_cash")) or 0.0) if ocf_v is not None else None
                fcf_v = (ocf_v - capex_v) if (ocf_v is not None and capex_v is not None) else None
                ind_r = ind_map.get((code, yr_i), {})
                annual_cache_rows.append({
                    "code": code, "fiscal_year": yr_i,
                    "operating_income": inc_v,
                    "operating_costs": _to_float(r.get("operating_costs")),
                    "operating_profit": _to_float(r.get("operating_profit")),
                    "sales_fee": _to_float(r.get("sales_fee")),
                    "manage_fee": _to_float(r.get("manage_fee")),
                    "rd_fee": _to_float(r.get("research_and_development_expenses")),
                    "interest_expense": _to_float(r.get("interest_expenses")),
                    "parent_net_profit": np_v, "basic_eps": eps_v,
                    "ocf": ocf_v, "capex": capex_v, "fcf": fcf_v,
                    "invest_cf": _to_float(cf_r.get("invest_cash_flow_net")),
                    "finance_cf": _to_float(cf_r.get("financing_cash_flow_net")),
                    "div_interest_cash": _to_float(cf_r.get("pay_dividends_profits_interest_cash")),
                    "cash_on_hand": _to_float(bs_r.get("cash")),
                    "accounts_receivable": _to_float(bs_r.get("accounts_receivable")),
                    "current_assets": _to_float(bs_r.get("total_current_assets")),
                    "assets_total": _to_float(bs_r.get("assets_total")),
                    "total_debt": _to_float(bs_r.get("total_debt")),
                    "holder_equity": eq_by_yr.get(yr_i),
                    "official_wroe": ind_r.get("official_wroe"),
                    "official_deduct_wroe": ind_r.get("official_deduct_wroe"),
                    "official_debt_ratio": ind_r.get("official_debt_ratio"),
                })
                if len(computed_roes) < 3:
                    eq_end, eq_beg = eq_by_yr.get(yr_i), eq_by_yr.get(yr_i - 1)
                    denom = ((eq_end + eq_beg) / 2.0) if (eq_end and eq_beg and eq_end + eq_beg > 0) else eq_end
                    if np_v is not None and denom and denom > 0:
                        computed_roes.append(np_v / denom * 100.0)
                    if ind_r.get("official_wroe") is not None:
                        off_roes.append(float(ind_r["official_wroe"]))
                    if ind_r.get("official_deduct_wroe") is not None:
                        off_ded_roes.append(float(ind_r["official_deduct_wroe"]))

            roe_pct = round(off_roes[0], 2) if off_roes else (round(computed_roes[0], 2) if computed_roes else np.nan)
            roe_avg_3y = round(float(np.mean(off_roes)), 2) if off_roes else (round(float(np.mean(computed_roes)), 2) if computed_roes else np.nan)
            off_roe_val = round(off_roes[0], 2) if off_roes else np.nan
            off_ded_val = round(off_ded_roes[0], 2) if off_ded_roes else np.nan
            off_roe_3y = round(float(np.mean(off_roes)), 2) if off_roes else np.nan

            # 最新报告期同比（利润 + 营收）
            yoy, q_label = _compute_q_yoy(inc_q.get(thsc, []), "parent_holder_net_profit")
            rev_yoy, _ = _compute_q_yoy(inc_q.get(thsc, []), "operating_income")
            if yoy is None and len(ia_list) >= 2:
                np0, np1 = _to_float(ia_list[0].get("parent_holder_net_profit")), _to_float(ia_list[1].get("parent_holder_net_profit"))
                if np0 is not None and np1 is not None and abs(np1) > 1e-6:
                    yoy = round((np0 - np1) / abs(np1) * 100.0, 2)
                    q_label = f"{ia_list[0].get('fiscal_year')}FY"

            # 最新资产负债率
            bs_latest = (bs_q.get(thsc) or ba_list or [{}])[0]
            assets, debt = _to_float(bs_latest.get("assets_total")), _to_float(bs_latest.get("total_debt"))
            debt_ratio = round(debt / assets * 100.0, 2) if (assets and assets > 0 and debt is not None) else np.nan
            cash_latest = _to_float(bs_latest.get("cash"))

            # 总股本与市值估算（用归属财年对应年报 EPS；金融股不计算传统 FCF）
            fy_yr = dm["div_fy_year"]
            inc_fy = next((x for x in ia_list if x.get("fiscal_year") == fy_yr), ia_list[0] if ia_list else {})
            eps_fy = _to_float(inc_fy.get("basic_eps"))
            np_fy = _to_float(inc_fy.get("parent_holder_net_profit"))
            shares_est = (np_fy / eps_fy) if (eps_fy and abs(eps_fy) > 1e-6 and np_fy and np_fy > 0) else None
            mcap = round((shares_est * price) / 1e8, 2) if (shares_est and price and price > 0) else np.nan
            mcap_basis = "年报EPS反推估算" if pd.notna(mcap) else "缺失"

            dps_fy = _to_float(dm["dps_fy"])
            # 优先使用精确的全年合并口径 dps_fy / eps_fy（防止中报+年报分母不同错算），缺失时再退回同花顺单笔派息率
            if dps_fy is not None and eps_fy and eps_fy > 0:
                payout_fy = round(dps_fy / eps_fy * 100.0, 2)
            else:
                payout_fy = _to_float(dm["payout_fy_pct"])

            total_div_fy = dm["total_div_yuan_fy"] or ((dps_fy * shares_est) if (dps_fy and shares_est) else None)
            total_div_3y = dm["total_div_yuan_3y"] or ((total_div_fy * 3.0) if total_div_fy else None)

            fcf_cov, fcf_3y_cov, cash_yrs = np.nan, np.nan, np.nan
            if not is_fin:
                if total_div_fy and total_div_fy > 0 and cash_latest is not None:
                    cash_yrs = round(cash_latest / total_div_fy, 2)
                if ca_list and total_div_fy and total_div_fy > 0:
                    ocf0 = _to_float(ca_list[0].get("act_cash_flow_net"))
                    cap0 = abs(_to_float(ca_list[0].get("pay_fixed_assets_etc_cash")) or 0.0)
                    if ocf0 is not None:
                        fcf_cov = round((ocf0 - cap0) / total_div_fy, 2)
                fcfs_3y = []
                for cr in ca_list[:3]:
                    o_v = _to_float(cr.get("act_cash_flow_net"))
                    c_v = abs(_to_float(cr.get("pay_fixed_assets_etc_cash")) or 0.0)
                    if o_v is not None:
                        fcfs_3y.append(o_v - c_v)
                if fcfs_3y:
                    avg_fcf = sum(fcfs_3y) / len(fcfs_3y)
                    # 用同期间均分红对比近3年均FCF，避免回A不满3年导致分子分母年数错配
                    ann_div_ref = (dm["total_div_yuan_3y"] / min(3, max(1, dm["consecutive_div_years"]))) if dm["total_div_yuan_3y"] else total_div_fy
                    if ann_div_ref and ann_div_ref > 0:
                        fcf_3y_cov = round(avg_fcf / ann_div_ref, 2)

            # 近 1/3/5 年双分位及波动率、回撤、股债利差拓展指标
            row_trade_date = trade_date_str
            px_n = px_none_map.get(code, pd.DataFrame())
            px_f = px_fwd_map.get(code, pd.DataFrame())
            if not px_n.empty:
                row_trade_date = str(px_n["trade_date"].max())[:10]
            rf_now = float(self.db.get_meta("cn_10y_bond_yield_pct", "1.5497")) if self.db else 1.5497
            mw = compute_multi_window_metrics(px_n, px_f, dm["annual_dps_map"], annual_eps_map, dm["dy_fy_pct"], pe_ttm, rf_yield_pct=rf_now)

            rows.append({
                "code": code, "name": name, "trade_date": row_trade_date, "price": price,
                "pe_ttm": round(pe_ttm, 2) if pe_ttm is not None else np.nan,
                "pb": round(pb, 2) if pb is not None else np.nan,
                "ps_ttm": round(ps_ttm, 2) if ps_ttm is not None else np.nan,
                "pcf_ttm": round(pcf_ttm, 2) if pcf_ttm is not None else np.nan,
                "market_cap_billion": mcap, "mcap_basis": mcap_basis,
                "div_fy_year": dm["div_fy_year"], "dps_fy": dm["dps_fy"], "dy_fy_pct": dm["dy_fy_pct"],
                "payout_fy_pct": round(payout_fy, 2) if pd.notna(payout_fy) else np.nan,
                "dps_365d": dm["dps_365d"], "dy_365d_pct": dm["dy_365d_pct"],
                "div_freq_shift": dm["div_freq_shift"],
                "dividend_yield_pct": dm["dividend_yield_pct"], "dps_ttm": dm["dps_ttm"],
                "dividend_basis": f"{dm['dividend_basis']}({'同花顺明细' if has_true_yr else '扶摇除权'})",
                "consecutive_div_years": dm["consecutive_div_years"],
                "dps_cagr_5y_pct": dm["dps_cagr_5y_pct"],
                "dps_no_cut_ratio_5y": dm["dps_no_cut_ratio_5y"],
                "roe_pct": roe_pct, "roe_avg_3y_pct": roe_avg_3y,
                "official_roe_pct": off_roe_val, "official_deduct_roe_pct": off_ded_val,
                "official_roe_avg_3y_pct": off_roe_3y,
                "latest_report_period": q_label, "profit_yoy_pct": yoy if yoy is not None else np.nan,
                "revenue_yoy_pct": rev_yoy if rev_yoy is not None else np.nan,
                "debt_ratio_pct": debt_ratio, "payout_ratio_pct": round(payout_fy, 2) if pd.notna(payout_fy) else np.nan,
                "fcf_to_dividend": fcf_cov, "fcf_3y_to_div_3y": fcf_3y_cov, "cash_to_div_years": cash_yrs,
                "pb_pct_rank_5y": np.nan,
                **{k: (v if v is not None else np.nan) for k, v in mw.items()},
                "list_date": meta.get("list_date") or "", "data_source": "fuyao+ths" if has_true_yr else "fuyao",
            })

        if self.db and annual_cache_rows:
            upsert_financial_annual(self.db, annual_cache_rows)
        self.last_run_stats = {
            "total_codes": len(codes),
            "updated_div_codes": len(updated_div_codes),
            "fallback_div_codes": fallback_div_codes,
            "stale_div_codes": stale_div_codes,
            "errors": fetch_errors[:30],
            "endpoint_health": self.client.health_snapshot(),
        }
        div_all = pd.concat(all_divs, ignore_index=True) if all_divs else pd.DataFrame()
        return pd.DataFrame(rows), div_all
