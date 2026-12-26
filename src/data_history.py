"""历史财报官方指标缓存、同花顺归属期分红补齐与近5年股息率/PE分位计算。"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.database import DividendDB
from src.db_cache import (
    get_cached_indicator_map,
    read_price_history,
    upsert_financial_annual,
    upsert_price_history,
)
from src.dividend_metrics import (
    CST,
    ms_to_cst_date,
    parse_amount_yuan,
    parse_cash_div_per_share,
    strip_code,
    to_thscode,
)
from src.fuyao_client import FuyaoClient

logger = logging.getLogger(__name__)


def date_to_cst_ms(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=CST).timestamp() * 1000)


def fetch_ths_dividend_records(code: str) -> Tuple[pd.DataFrame, bool]:
    """拉取同花顺分红明细（含真实归属报告期、方案进度、分红总额与股利支付率）。"""
    pure = strip_code(code)
    try:
        import akshare as ak  # type: ignore

        raw = ak.stock_fhps_detail_ths(symbol=pure)
    except Exception as exc:
        logger.debug("同花顺分红明细 %s 失败: %s", pure, str(exc)[:100])
        return pd.DataFrame(), False
    if raw is None or raw.empty:
        return pd.DataFrame(), False

    rows = []
    for _, r in raw.iterrows():
        rp = str(r.get("报告期", "")).strip()
        ym = re.search(r"(20\d{2}|19\d{2})", rp)
        if not ym:
            continue
        report_year = ym.group(1)
        plan_desc = str(r.get("分红方案说明", "")).strip()
        progress = str(r.get("方案进度", "")).strip()
        ex_raw = str(r.get("A股除权除息日", "")).strip()
        ex_date = "" if ex_raw.lower() in ("nat", "none", "nan", "--") else ex_raw[:10]
        dps = parse_cash_div_per_share(plan_desc)
        if dps is None or dps <= 0:
            continue
        if progress and any(k in progress for k in ("预案", "董事会", "未通过")):
            continue
        payout = pd.to_numeric(str(r.get("股利支付率", "")).replace("%", "").strip(), errors="coerce")
        total_yuan = parse_amount_yuan(r.get("分红总额"))
        rows.append(
            {
                "code": pure,
                "report_year": report_year,
                "cash_div_per_share": dps,
                "ex_dividend_date": ex_date,
                "payout_ratio_pct": float(payout) if pd.notna(payout) else np.nan,
                "total_div_yuan": float(total_yuan) if total_yuan is not None else np.nan,
                "plan_desc": f"{rp} {plan_desc}" + (f" [{progress}]" if progress else ""),
            }
        )
    return pd.DataFrame(rows), bool(rows)


def sync_official_indicators(
    client: FuyaoClient,
    db: Optional[DividendDB],
    codes: List[str],
    years: List[int],
) -> Dict[Tuple[str, int], Dict[str, Optional[float]]]:
    """按 (code, fiscal_year) 增量拉取扶摇官方加权 ROE、扣非 ROE 与资产负债率并永久缓存。"""
    cached = get_cached_indicator_map(db, codes) if db else {}
    new_rows: List[Dict[str, Any]] = []
    out: Dict[Tuple[str, int], Dict[str, Optional[float]]] = dict(cached)

    for code in codes:
        pure = strip_code(code)
        thsc = to_thscode(pure)
        for yr in years:
            key = (pure, int(yr))
            if key in cached:
                continue
            try:
                ind = client.fetch_financial_indicators(thsc, f"{yr}-4")
                wroe = ind.get("index_weighted_avg_roe")
                ded = ind.get("index_deduct_weighted_avg_roe")
                dr = ind.get("assets_debt_ratio")
                if wroe is not None or ded is not None or dr is not None:
                    out[key] = {"official_wroe": wroe, "official_deduct_wroe": ded, "official_debt_ratio": dr}
                    new_rows.append(
                        {
                            "code": pure, "fiscal_year": int(yr),
                            "official_wroe": wroe, "official_deduct_wroe": ded, "official_debt_ratio": dr,
                        }
                    )
            except Exception as exc:
                logger.debug("扶摇官方指标 %s %d-4 失败: %s", thsc, yr, str(exc)[:100])
    if db and new_rows:
        upsert_financial_annual(db, new_rows)
        logger.info("已新增缓存扶摇官方年报指标 %d 条（历史年报后续免重复请求）", len(new_rows))
    return out


def sync_price_history(
    client: FuyaoClient,
    db: DividendDB,
    code: str,
    years: int = 5,
    adjust: str = "none",
    as_of: Optional[date] = None,
) -> pd.DataFrame:
    """增量同步单股历史日 K（内部走更稳定的 historical-batch）。"""
    sync_price_history_batch(client, db, [code], years=years, adjust=adjust, as_of=as_of)
    return read_price_history(db, strip_code(code), adjust=adjust)


def sync_price_history_batch(
    client: FuyaoClient,
    db: DividendDB,
    codes: List[str],
    years: int = 5,
    adjust: str = "none",
    as_of: Optional[date] = None,
) -> Dict[str, pd.DataFrame]:
    """批量增量同步多股历史日 K 至本地 SQLite 缓存（每次 10 只）。"""
    today = as_of or date.today()
    target_start = today - timedelta(days=int(years * 365.25))
    need_full: List[str] = []
    need_inc: List[Tuple[str, date]] = []

    for code in dict.fromkeys(strip_code(c) for c in codes):
        cached = read_price_history(db, code, adjust=adjust)
        if cached.empty or len(cached) < 100:
            need_full.append(code)
            continue
        try:
            max_dt = datetime.strptime(str(cached["trade_date"].max())[:10], "%Y-%m-%d").date()
            if (today - max_dt).days > 3:
                need_inc.append((code, max_dt - timedelta(days=5)))
        except ValueError:
            need_full.append(code)

    def _fetch_sina_daily(code: str, start_d: date, end_d: date, adj: str) -> List[Dict[str, Any]]:
        try:
            import akshare as ak  # type: ignore

            prefix = "sh" if code.startswith(("60", "68", "90")) else ("bj" if code.startswith(("43", "83", "87", "92")) else "sz")
            s_adj = "qfq" if adj == "forward" else ("hfq" if adj == "backward" else "")
            df = ak.stock_zh_a_daily(
                symbol=f"{prefix}{code}", start_date=start_d.strftime("%Y%m%d"), end_date=end_d.strftime("%Y%m%d"), adjust=s_adj
            )
            if df is None or df.empty:
                return []
            return [
                {"code": code, "trade_date": str(r["date"])[:10], "close_price": float(r["close"])}
                for _, r in df.iterrows()
                if pd.notna(r.get("close")) and float(r["close"]) > 0
            ]
        except Exception as exc:
            logger.debug("新浪日 K 回退失败 %s: %s", code, str(exc)[:90])
            return []

    def _pull_group(target_list: List[str], s_dt: date) -> List[Dict[str, Any]]:
        if not target_list:
            return []
        collected: List[Dict[str, Any]] = []
        got_codes = set()
        for i in range(0, len(target_list), 10):
            batch = target_list[i : i + 10]
            try:
                data_map = client.fetch_prices_historical_batch(
                    [to_thscode(c) for c in batch], date_to_cst_ms(s_dt), date_to_cst_ms(today + timedelta(days=1)), adjust=adjust
                )
                for thsc, items in data_map.items():
                    pure = strip_code(thsc)
                    for it in items:
                        d = ms_to_cst_date(it.get("date_ms"))
                        cp = it.get("close_price")
                        if d is not None and cp is not None and float(cp) > 0:
                            collected.append({"code": pure, "trade_date": d.strftime("%Y-%m-%d"), "close_price": float(cp)})
                            got_codes.add(pure)
            except Exception as exc:
                logger.warning("扶摇批量日 K 第 %d 批失败(%s)，改用新浪日 K 兜底", i // 10 + 1, str(exc)[:80])
            for c in batch:
                if c not in got_codes:
                    s_rows = _fetch_sina_daily(c, s_dt, today, adjust)
                    if s_rows:
                        collected.extend(s_rows)
                        got_codes.add(c)
        return collected

    all_rows: List[Dict[str, Any]] = []
    all_rows.extend(_pull_group(need_full, target_start))
    if need_inc:
        earliest = min(dt for _, dt in need_inc)
        all_rows.extend(_pull_group([c for c, _ in need_inc], earliest))

    if all_rows:
        upsert_price_history(db, all_rows, adjust=adjust)
        logger.info("批量缓存日 K（adjust=%s）新增/更新 %d 行", adjust, len(all_rows))
    return {strip_code(c): read_price_history(db, strip_code(c), adjust=adjust) for c in dict.fromkeys(codes)}


def compute_5y_valuation_percentiles(
    px_none_df: pd.DataFrame,
    annual_dps_map: Dict[int, float],
    annual_eps_map: Dict[int, float],
    current_dy: Optional[float],
    current_pe: Optional[float],
) -> Tuple[Optional[float], Optional[float], pd.DataFrame]:
    """用不复权历史日收盘价 + 对应归属财年 DPS/EPS 计算近 5 年股息率分位与 PE 分位。

    返回: (dy_pct_rank_5y, pe_pct_rank_5y, series_df)
    """
    if px_none_df is None or px_none_df.empty:
        return None, None, pd.DataFrame()
    df = px_none_df.copy()
    df["dt"] = pd.to_datetime(df["trade_date"], errors="coerce")
    df = df.dropna(subset=["dt", "close_price"]).sort_values("dt")
    if df.empty:
        return None, None, pd.DataFrame()
    df["yr"] = df["dt"].dt.year
    # t 年使用 t-1 归属财年 DPS / EPS（无前瞻偏差）
    df["dps_ref"] = df["yr"].apply(lambda y: annual_dps_map.get(y - 1) or annual_dps_map.get(y))
    df["eps_ref"] = df["yr"].apply(lambda y: annual_eps_map.get(y - 1) or annual_eps_map.get(y))
    df["hist_dy"] = np.where((df["dps_ref"].notna()) & (df["close_price"] > 0), df["dps_ref"] / df["close_price"] * 100.0, np.nan)
    df["hist_pe"] = np.where((df["eps_ref"].notna()) & (df["eps_ref"] > 0), df["close_price"] / df["eps_ref"], np.nan)

    dy_rank = None
    dy_series = df["hist_dy"].dropna()
    if len(dy_series) >= 60 and current_dy is not None and pd.notna(current_dy):
        dy_rank = round(float((dy_series <= float(current_dy)).mean() * 100.0), 1)

    pe_rank = None
    pe_series = df["hist_pe"].dropna()
    pe_series = pe_series[(pe_series > 0) & (pe_series < 120)]
    if len(pe_series) >= 60 and current_pe is not None and pd.notna(current_pe) and float(current_pe) > 0:
        pe_rank = round(float((pe_series <= float(current_pe)).mean() * 100.0), 1)

    return dy_rank, pe_rank, df[["trade_date", "close_price", "hist_dy", "hist_pe"]]
