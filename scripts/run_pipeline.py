"""红利研究院 - 一键更新合并池（精选池 ∪ 中证红利 ∪ 红利低波）、1/3/5年分位与宋体Excel。"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Set

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd

from src.config_loader import load_core_watchlist, load_screening_rules
from src.data_fetcher import AShareDividendFetcher, create_fetcher, fetch_cn_10y_bond_yield
from src.database import DividendDB
from src.db_cache import read_index_membership, replace_index_membership
from src.dividend_metrics import strip_code
from src.industry_map import read_industry_map, sync_ths_industry_map
from src.pool_loader import load_unified_scored_pool
from src.report_exporter import export_workbench_excel

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def run(mode: str = "index", source: str = "auto") -> Path:
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()

    watchlist_df = load_core_watchlist()
    db.upsert_watchlist(watchlist_df, replace_all=True)
    wl_codes: List[str] = [strip_code(c) for c in watchlist_df["code"].tolist()]
    sector_map: Dict[str, str] = {strip_code(r["code"]): str(r["sector"]) for _, r in watchlist_df.iterrows()}

    ds_note = "离线本地数仓"
    if mode != "offline":
        ds_cfg = rules.get("data_source", {})
        preferred = ds_cfg.get("preferred", "auto") if source == "auto" else source
        if ds_cfg.get("auto_fetch_rf_bond_yield", True):
            rf_res = fetch_cn_10y_bond_yield()
            if rf_res:
                rf_val, rf_dt = rf_res
                rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = rf_val
                rules["benchmark"]["cn_10y_bond_yield_date"] = rf_dt
                db.set_meta("cn_10y_bond_yield_pct", str(rf_val))
                db.set_meta("cn_10y_bond_yield_date", rf_dt)
                logger.info("已更新中国10年期国债收益率基准: %.4f%%（%s）", rf_val, rf_dt)

        fetcher, ds_note = create_fetcher(preferred=preferred, db=db)
        logger.info("当前数据源: %s", ds_note)

        # 动态拉取中证红利(000922) 与 红利低波(H30269) 成分股并合并入全部个股
        target_codes: List[str] = list(wl_codes)
        target_set: Set[str] = set(target_codes)
        if mode in ("index", "all"):
            ak_fb = AShareDividendFetcher()
            today_str = datetime.now().strftime("%Y-%m-%d")
            for idx_code in ("000922", "H30269"):
                try:
                    cons = fetcher.fetch_index_constituents(idx_code)
                except Exception as exc:
                    logger.info("主源未返回指数 %s 成分(%s)，改用 AkShare 中证指数接口", idx_code, str(exc)[:70])
                    cons = ak_fb.fetch_index_constituents(idx_code)
                if not cons.empty:
                    replace_index_membership(db, idx_code, cons, today_str)
                    logger.info("已同步指数 %s 成分股: %d 只", idx_code, len(cons))
                    for c in cons["code"].apply(strip_code).tolist():
                        if c not in target_set:
                            target_codes.append(c)
                            target_set.add(c)

        if getattr(fetcher, "source_name", "") == "fuyao":
            spot_df = fetcher.fetch_all_a_spot()
            ind_map = sync_ths_industry_map(fetcher.client, db, target_codes)
            for c in target_codes:
                if c not in sector_map and c in ind_map:
                    sector_map[c] = ind_map[c]
        else:
            spot_df = watchlist_df[["code", "name"]].copy()
            spot_df["code"] = spot_df["code"].apply(strip_code)
            for col in ("price", "pe_ttm", "pb", "market_cap_billion"):
                spot_df[col] = float("nan")
            ind_map = read_industry_map(db)
            for c in target_codes:
                if c not in sector_map and c in ind_map:
                    sector_map[c] = ind_map[c]

        logger.info("开始全量拉取合并池 %d 只标的（含 1/3/5 年双分位、波动回撤与官方 ROE 缓存）...", len(target_codes))
        if getattr(fetcher, "source_name", "") == "fuyao":
            enriched_df, div_hist_df = fetcher.enrich_snapshots_with_dividends(
                spot_df, target_codes, sector_map=sector_map, history_codes=target_codes
            )
        else:
            enriched_df, div_hist_df = fetcher.enrich_snapshots_with_dividends(spot_df, target_codes, sector_map=sector_map)

        m922 = set(read_index_membership(db, "000922")["code"].astype(str).str.zfill(6))
        m269 = set(read_index_membership(db, "H30269")["code"].astype(str).str.zfill(6))
        wl_set = set(wl_codes)
        enriched_df["in_core_pool"] = enriched_df["code"].apply(lambda c: 1 if strip_code(c) in wl_set else 0)
        enriched_df["in_csi_div"] = enriched_df["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
        enriched_df["in_low_vol"] = enriched_df["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)

        snap_dt = str(enriched_df["trade_date"].dropna().max()) if "trade_date" in enriched_df.columns and enriched_df["trade_date"].notna().any() else datetime.now().strftime("%Y-%m-%d")
        db.save_market_snapshots(enriched_df, snapshot_date=snap_dt)
        db.save_dividend_history(div_hist_df, replace_codes=target_codes)
        db.set_meta("last_run_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        db.set_meta("last_trade_date", snap_dt)
        db.set_meta("last_run_mode", mode)
        db.set_meta("last_data_source", ds_note)
        logger.info("数仓写入完成：行情日期 %s，快照 %d 条，分红明细 %d 条", snap_dt, len(enriched_df), len(div_hist_df))
    else:
        rf_saved = db.get_meta("cn_10y_bond_yield_pct")
        if rf_saved:
            rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
            rules["benchmark"]["cn_10y_bond_yield_date"] = db.get_meta("cn_10y_bond_yield_date")

    scored, pool_stats = load_unified_scored_pool(db, rules)
    sector_summary = (
        scored.groupby("sector", as_index=False)
        .agg(
            标的数量=("code", "count"),
            平均财年股息率=("dividend_yield_pct", "mean"),
            平均官方ROE=("official_roe_pct", "mean"),
            平均五维分=("score", "mean"),
            击球区数量=("action_signal", lambda s: int((s == "击球区(可分批攒股)").sum())),
            通过硬筛选=("hard_filter_pass", "sum"),
        )
        .round(2)
        .sort_values(by="平均五维分", ascending=False)
    )
    warning_df = scored[
        (scored["red_flag_count"] > 0)
        | (~scored.get("div_freq_shift", pd.Series("", index=scored.index)).astype(str).str.contains("稳定"))
    ].copy()
    out_path = export_workbench_excel(scored, sector_summary, warning_df=warning_df)
    logger.info("红利研究院合并池（%d 只）宋体 Excel 看板已生成: %s", pool_stats["total"], out_path)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="红利研究院合并池数据更新流水线")
    parser.add_argument("--mode", choices=["index", "all", "watchlist", "offline"], default="index")
    parser.add_argument("--source", choices=["auto", "fuyao", "akshare"], default="auto")
    args = parser.parse_args()
    run(mode=args.mode, source=args.source)


if __name__ == "__main__":
    main()
