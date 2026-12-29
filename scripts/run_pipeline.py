"""红利研究院 - 一键更新合并池、边际异动冻结、后验校验、可选告警与宋体 Excel 导出。"""
from __future__ import annotations

import argparse
import logging
import sys
import time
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
from src.diagnostics import new_trace_id, save_pipeline_run
from src.dividend_metrics import strip_code
from src.history_diff import compute_snapshot_diff, persist_signal_events, seed_initial_signal_baseline
from src.industry_map import read_industry_map, sync_ths_industry_map
from src.notifier import dispatch_edge_alerts
from src.pool_loader import load_unified_scored_pool
from src.report_exporter import export_workbench_excel
from src.signal_outcomes import evaluate_signal_outcomes
from src.trading_calendar import is_trading_day

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def run(mode: str = "index", source: str = "auto", notify: bool = False, dry_run_notify: bool = False, only_trading_day: bool = False) -> Path:
    t0 = time.monotonic()
    trace_id = new_trace_id()
    started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if only_trading_day and mode != "offline" and not is_trading_day(datetime.now().date()):
        logger.info("今日非 A 股交易日，跳过线上更新（如需强制执行请去掉 --only-trading-day）。")
        return Path("")

    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()
    watchlist_df = load_core_watchlist()
    db.upsert_watchlist(watchlist_df, replace_all=True)
    wl_codes: List[str] = [strip_code(c) for c in watchlist_df["code"].tolist()]
    sector_map: Dict[str, str] = {strip_code(r["code"]): str(r["sector"]) for _, r in watchlist_df.iterrows()}

    ds_note = "离线本地数仓"
    fetch_stats: Dict = {"total_codes": len(wl_codes), "updated_div_codes": 0, "stale_div_codes": [], "errors": []}
    run_status = "ok"
    try:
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
            logger.info("[%s] 当前数据源: %s", trace_id, ds_note)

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

            if getattr(fetcher, "source_name", "") == "fuyao":
                enriched_df, div_hist_df = fetcher.enrich_snapshots_with_dividends(spot_df, target_codes, sector_map=sector_map, history_codes=target_codes)
                fetch_stats = getattr(fetcher, "last_run_stats", fetch_stats)
            else:
                enriched_df, div_hist_df = fetcher.enrich_snapshots_with_dividends(spot_df, target_codes, sector_map=sector_map)
                fetch_stats["total_codes"] = len(target_codes)
                fetch_stats["updated_div_codes"] = int(div_hist_df["code"].nunique()) if not div_hist_df.empty else 0

            m922 = set(read_index_membership(db, "000922")["code"].astype(str).str.zfill(6))
            m269 = set(read_index_membership(db, "H30269")["code"].astype(str).str.zfill(6))
            wl_set = set(wl_codes)
            enriched_df["in_core_pool"] = enriched_df["code"].apply(lambda c: 1 if strip_code(c) in wl_set else 0)
            enriched_df["in_csi_div"] = enriched_df["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
            enriched_df["in_low_vol"] = enriched_df["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)

            snap_dt = str(enriched_df["trade_date"].dropna().max()) if "trade_date" in enriched_df.columns and enriched_df["trade_date"].notna().any() else datetime.now().strftime("%Y-%m-%d")
            db.save_market_snapshots(enriched_df, snapshot_date=snap_dt)
            db.save_dividend_history(div_hist_df, replace_codes=target_codes)  # 内部已实施 last-good 保护
            db.set_meta("last_run_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            db.set_meta("last_trade_date", snap_dt)
            db.set_meta("last_run_mode", mode)
            db.set_meta("last_data_source", ds_note)
            if fetch_stats.get("stale_div_codes") or fetch_stats.get("errors"):
                run_status = "degraded"
        else:
            rf_saved = db.get_meta("cn_10y_bond_yield_pct")
            if rf_saved:
                rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
                rules["benchmark"]["cn_10y_bond_yield_date"] = db.get_meta("cn_10y_bond_yield_date")

        scored, pool_stats = load_unified_scored_pool(db, rules)
        diff = compute_snapshot_diff(db, scored, rules)
        if diff["events"]:
            new_ev = persist_signal_events(db, diff["events"])
            logger.info("[%s] 新增边际异动事件: %d 条", trace_id, new_ev)
        else:
            seeded = seed_initial_signal_baseline(db, scored)
            if seeded:
                logger.info("[%s] 已建立首日冻结信号基线: %d 条", trace_id, seeded)
        eval_cnt = evaluate_signal_outcomes(db)
        if eval_cnt:
            logger.info("[%s] 已更新后验校验记录: %d 条", trace_id, eval_cnt)

        if notify or dry_run_notify:
            res = dispatch_edge_alerts(db, diff["events"], diff["current_date"], dry_run=dry_run_notify)
            logger.info("[%s] 边缘告警结果: status=%s, sent=%s, skipped_cooldown=%s", trace_id, res.get("status"), res.get("sent_count"), res.get("skipped_cooldown"))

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
        logger.info("[%s] 红利研究院合并池（%d 只）宋体 Excel 已生成: %s", trace_id, pool_stats["total"], out_path)
        save_pipeline_run(db, {
            "trace_id": trace_id, "mode": mode, "source_note": ds_note,
            "started_at": started_at, "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": run_status, "total_codes": fetch_stats.get("total_codes", pool_stats["total"]),
            "updated_div_codes": fetch_stats.get("updated_div_codes", 0),
            "stale_div_codes": len(fetch_stats.get("stale_div_codes") or []),
            "stale_codes": fetch_stats.get("stale_div_codes") or [],
            "errors": fetch_stats.get("errors") or [],
            "duration_sec": time.monotonic() - t0,
            "summary": {"pool_total": pool_stats["total"], "edge_events": len(diff["events"]), "excel": out_path.name},
        })
        return out_path
    except Exception as exc:
        save_pipeline_run(db, {
            "trace_id": trace_id, "mode": mode, "source_note": ds_note,
            "started_at": started_at, "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": "failed", "total_codes": fetch_stats.get("total_codes", 0),
            "updated_div_codes": fetch_stats.get("updated_div_codes", 0),
            "stale_div_codes": len(fetch_stats.get("stale_div_codes") or []),
            "errors": [f"{type(exc).__name__}: {str(exc)[:180]}"],
            "duration_sec": time.monotonic() - t0, "summary": {},
        })
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="红利研究院合并池数据更新流水线")
    parser.add_argument("--mode", choices=["index", "all", "watchlist", "offline"], default="index")
    parser.add_argument("--source", choices=["auto", "fuyao", "akshare"], default="auto")
    parser.add_argument("--notify", action="store_true", help="推送未冷却的关键边际异动")
    parser.add_argument("--dry-run-notify", action="store_true", help="仅预览推送内容，不实际发送")
    parser.add_argument("--only-trading-day", action="store_true", help="非 A 股交易日跳过线上拉数")
    args = parser.parse_args()
    run(mode=args.mode, source=args.source, notify=args.notify, dry_run_notify=args.dry_run_notify, only_trading_day=args.only_trading_day)


if __name__ == "__main__":
    main()
