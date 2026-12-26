"""大A攒股收息工作台 - V2 数据更新、双指数雷达、五维打分与宋体 Excel 导出流水线。"""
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

from src.config_loader import PROCESSED_DATA_DIR, load_core_watchlist, load_screening_rules
from src.data_fetcher import AShareDividendFetcher, create_fetcher, fetch_cn_10y_bond_yield
from src.database import DividendDB
from src.db_cache import read_index_membership, replace_index_membership
from src.dividend_metrics import strip_code
from src.portfolio import evaluate_portfolio
from src.report_exporter import export_workbench_excel
from src.screener import DividendScreener

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def _annotate_index_flags(df: pd.DataFrame, db: DividendDB) -> pd.DataFrame:
    out = df.copy()
    m922 = set(read_index_membership(db, "000922")["code"].astype(str).str.zfill(6))
    m269 = set(read_index_membership(db, "H30269")["code"].astype(str).str.zfill(6))
    out["in_csi_div"] = out["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
    out["in_low_vol"] = out["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)
    return out


def run(mode: str = "watchlist", source: str = "auto", full_a_limit: int = 120) -> Path:
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()

    watchlist_df = load_core_watchlist()
    db.upsert_watchlist(watchlist_df, replace_all=True)
    wl_codes: List[str] = [strip_code(c) for c in watchlist_df["code"].tolist()]
    wl_set: Set[str] = set(wl_codes)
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
        if mode == "full_a" or getattr(fetcher, "source_name", "") == "fuyao":
            spot_df = fetcher.fetch_all_a_spot()
        else:
            spot_df = watchlist_df[["code", "name"]].copy()
            spot_df["code"] = spot_df["code"].apply(strip_code)
            for col in ("price", "pe_ttm", "pb", "market_cap_billion"):
                spot_df[col] = float("nan")

        target_codes: List[str] = list(wl_codes)
        target_set: Set[str] = set(target_codes)

        # 顺带尝试更新双指数成分映射（index 模式必拉；watchlist 模式若缓存为空也拉一次）
        need_idx = (mode == "index") or read_index_membership(db, "000922").empty
        if need_idx:
            ak_fb = AShareDividendFetcher()
            today_str = datetime.now().strftime("%Y-%m-%d")
            for idx_code in ("000922", "H30269"):
                try:
                    cons = fetcher.fetch_index_constituents(idx_code)
                except Exception as exc:
                    logger.info("主源未返回指数 %s 成分(%s)，改用 AkShare 中证指数接口", idx_code, str(exc)[:80])
                    cons = ak_fb.fetch_index_constituents(idx_code)
                if not cons.empty:
                    replace_index_membership(db, idx_code, cons, today_str)
                    logger.info("已更新指数 %s 成分股: %d 只", idx_code, len(cons))
                    if mode == "index":
                        for c in cons["code"].apply(strip_code).tolist():
                            if c not in target_set:
                                target_codes.append(c)
                                target_set.add(c)

        if mode == "full_a" and not spot_df.empty:
            cands = spot_df[~spot_df["name"].astype(str).str.contains("ST|退", case=False, na=False)]
            for c in cands["code"].apply(strip_code).head(full_a_limit).tolist():
                if c not in target_set:
                    target_codes.append(c)
                    target_set.add(c)

        logger.info("开始拉取 %d 只标的（核心池 %d 只同步官方年报ROE与5年历史分位）...", len(target_codes), len(wl_codes))
        if getattr(fetcher, "source_name", "") == "fuyao":
            enriched_df, div_hist_df = fetcher.enrich_snapshots_with_dividends(
                spot_df, target_codes, sector_map=sector_map, history_codes=wl_codes
            )
        else:
            enriched_df, div_hist_df = fetcher.enrich_snapshots_with_dividends(spot_df, target_codes, sector_map=sector_map)

        enriched_df = _annotate_index_flags(enriched_df, db)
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
        ds_note = db.get_meta("last_data_source", "离线本地数仓")

    snaps = _annotate_index_flags(db.read_latest_snapshots(), db)
    screener = DividendScreener(rules)

    # 核心池 60 只打分
    wl_merged = watchlist_df.merge(snaps.drop(columns=["name", "in_csi_div", "in_low_vol"], errors="ignore"), on="code", how="left")
    wl_merged = _annotate_index_flags(wl_merged, db)
    scored_wl = screener.score_dataframe(wl_merged)

    # 双指数雷达池（不在核心池内但已拉到快照的成分股）
    radar_sn = snaps[~snaps["code"].isin(wl_set) & ((snaps["in_csi_div"] == 1) | (snaps["in_low_vol"] == 1))].copy()
    if not radar_sn.empty:
        radar_sn["tier"] = "双指数雷达池"
        radar_sn["sector"] = radar_sn["name"].apply(
            lambda n: "银行" if any(k in str(n) for k in ("银行", "农商", "城商")) else ("保险" if any(k in str(n) for k in ("保险", "人保", "平安", "太保", "人寿")) else "指数候选")
        )
        radar_sn["sub_sector"] = "-"
        radar_sn["target_yield_buy_pct"] = None
        scored_radar = screener.score_dataframe(radar_sn)
    else:
        scored_radar = pd.DataFrame()

    sector_summary = (
        scored_wl.groupby("sector", as_index=False)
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

    holdings = db.read_portfolio()
    portfolio_eval = evaluate_portfolio(holdings, scored_wl) if not holdings.empty else None
    bt_sum_path = PROCESSED_DATA_DIR / "backtest_summary.csv"
    bt_summary = pd.read_csv(bt_sum_path) if bt_sum_path.exists() else None

    meta_notes = pd.DataFrame([
        {"项目": "运行时间", "内容": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        {"项目": "最新行情日期", "内容": db.get_meta("last_trade_date", "-")},
        {"项目": "数据源", "内容": ds_note},
        {"项目": "10Y国债基准", "内容": f"{rules.get('benchmark', {}).get('cn_10y_bond_yield_pct')}%（{rules.get('benchmark', {}).get('cn_10y_bond_yield_date', '配置值')}）"},
        {"项目": "分红双轨口径", "内容": "主口径取最近完整归属财年合并分红(防1.5年叠期)；近365天实际除权合计作对照"},
        {"项目": "ROE口径", "内容": "扶摇官方加权ROE与扣非加权ROE(永久缓存已披露年报)"},
        {"项目": "估值分位口径", "内容": "不复权近5年日K / t-1财年DPS与EPS，避免前复权低估早年股价虚高股息率"},
        {"项目": "现金流排雷V2", "内容": "非金融按3年均FCF/分红(>=1.0x)与现金垫(>=2年)平滑单年CAPEX误杀；金融股不适用FCF红线"},
        {"项目": "回测限制", "内容": "以当前60只名单回溯历史存在幸存者与前视偏差，仅作特征与相对对比"},
    ])

    out_path = export_workbench_excel(
        scored_wl, sector_summary, portfolio_eval,
        meta_notes=meta_notes, radar_df=scored_radar, backtest_summary=bt_summary,
    )
    logger.info("V2 宋体 Excel 看板已生成: %s", out_path)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="大A攒股收息工作台 V2 数据更新流水线")
    parser.add_argument("--mode", choices=["watchlist", "index", "full_a", "offline"], default="watchlist")
    parser.add_argument("--source", choices=["auto", "fuyao", "akshare"], default="auto")
    parser.add_argument("--full-a-limit", type=int, default=120)
    args = parser.parse_args()
    run(mode=args.mode, source=args.source, full_a_limit=args.full_a_limit)


if __name__ == "__main__":
    main()
