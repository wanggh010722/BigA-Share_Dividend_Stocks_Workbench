"""合并池统一加载器：原精选核心池 ∪ 中证红利(000922) ∪ 红利低波(H30269)。"""
from __future__ import annotations

from typing import Dict, Set

import pandas as pd

from src.config_loader import load_core_watchlist
from src.database import DividendDB
from src.db_cache import read_index_membership
from src.dividend_metrics import strip_code
from src.industry_map import read_industry_map
from src.screener import DividendScreener


def _fallback_sector(name: str) -> str:
    n = str(name)
    if any(k in n for k in ("银行", "农商", "城商")):
        return "银行"
    if any(k in n for k in ("保险", "人保", "平安", "太保", "人寿")):
        return "保险"
    return "指数纳入"


def load_unified_scored_pool(db: DividendDB, rules: Dict) -> tuple[pd.DataFrame, Dict[str, int]]:
    """返回 (合并并打分后的全部个股 DataFrame, 指数计数统计)。"""
    wl = db.read_watchlist()
    if wl.empty:
        wl = load_core_watchlist()
        db.upsert_watchlist(wl, replace_all=True)
    wl["code"] = wl["code"].apply(strip_code)
    core_set: Set[str] = set(wl["code"].tolist())

    m922 = set(read_index_membership(db, "000922")["code"].astype(str).str.zfill(6))
    m269 = set(read_index_membership(db, "H30269")["code"].astype(str).str.zfill(6))
    ind_map = read_industry_map(db)
    snaps = db.read_latest_snapshots()

    if not snaps.empty:
        snaps["code"] = snaps["code"].apply(strip_code)
        # 合并范围 = 原精选核心池 ∪ 双指数最新成分股
        union_codes = core_set | m922 | m269
        sn_u = snaps[snaps["code"].isin(union_codes)].copy()
        wl_extra_cols = [c for c in wl.columns if c not in ("name",)]
        merged = sn_u.merge(wl[wl_extra_cols], on="code", how="left")
        # 核心池中若尚无快照也保留占位
        missing_core = wl[~wl["code"].isin(set(merged["code"].tolist()))]
        if not missing_core.empty:
            merged = pd.concat([merged, missing_core], ignore_index=True)
    else:
        merged = wl.copy()

    merged["in_core_pool"] = merged["code"].apply(lambda c: 1 if strip_code(c) in core_set else 0)
    merged["in_csi_div"] = merged["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
    merged["in_low_vol"] = merged["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)
    merged["tier"] = merged["tier"].fillna("指数纳入")
    merged["sector"] = merged.apply(
        lambda r: r["sector"] if pd.notna(r.get("sector")) and str(r.get("sector")).strip() else (ind_map.get(strip_code(r["code"])) or _fallback_sector(r.get("name", ""))),
        axis=1,
    )
    merged["sub_sector"] = merged["sub_sector"].fillna("-")
    merged["business_moat"] = merged["business_moat"].fillna("由中证红利/红利低波指数动态纳入")
    merged["key_risk_to_watch"] = merged["key_risk_to_watch"].fillna("请关注周期波动与分红可持续性")

    # 若快照未含最新计算的利差，动态补算
    rf = float(rules.get("benchmark", {}).get("cn_10y_bond_yield_pct", 1.5497))
    if "dy_spread_pct" not in merged.columns:
        merged["dy_spread_pct"] = pd.NA
    dy_col = (
        merged["dy_fy_pct"]
        if "dy_fy_pct" in merged.columns
        else (merged["dividend_yield_pct"] if "dividend_yield_pct" in merged.columns else pd.Series(pd.NA, index=merged.index))
    )
    merged["dy_spread_pct"] = merged["dy_spread_pct"].where(
        merged["dy_spread_pct"].notna(),
        (pd.to_numeric(dy_col, errors="coerce") - rf).round(2),
    )

    scored = DividendScreener(rules).score_dataframe(merged)
    stats = {
        "total": int(len(scored)),
        "core": int(scored["in_core_pool"].sum()),
        "added_from_index": int((scored["in_core_pool"] == 0).sum()),
        "csi_div": int(len(m922)),
        "low_vol": int(len(m269)),
        "both_idx": int(((scored["in_csi_div"] == 1) & (scored["in_low_vol"] == 1)).sum()),
    }
    return scored, stats
