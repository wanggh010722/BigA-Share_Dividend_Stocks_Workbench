"""运行诊断、数据源能力概览与脱敏健康检查（对齐 DSA DataCenter 只读契约）。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.database import DividendDB
from src.fuyao_client import mask_key_status
from src.notifier import mask_notifier_status
from src.trading_calendar import calendar_source, last_completed_trade_date, market_phase


def new_trace_id() -> str:
    return f"run-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"


def save_pipeline_run(db: DividendDB, record: Dict[str, Any]) -> None:
    """持久化一次更新任务的 RunDiagnosticSummary（fail-open，诊断失败不阻断主流程）。"""
    sql = """
    INSERT INTO pipeline_runs (
        trace_id, mode, source_note, started_at, finished_at, status,
        total_codes, updated_div_codes, stale_div_codes, stale_codes_json,
        errors_json, duration_sec, summary_json
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(trace_id) DO UPDATE SET
        finished_at=excluded.finished_at, status=excluded.status,
        total_codes=excluded.total_codes, updated_div_codes=excluded.updated_div_codes,
        stale_div_codes=excluded.stale_div_codes, stale_codes_json=excluded.stale_codes_json,
        errors_json=excluded.errors_json, duration_sec=excluded.duration_sec,
        summary_json=excluded.summary_json
    """
    vals = (
        str(record.get("trace_id") or new_trace_id()),
        str(record.get("mode") or ""),
        str(record.get("source_note") or ""),
        str(record.get("started_at") or ""),
        str(record.get("finished_at") or ""),
        str(record.get("status") or "unknown"),
        int(record.get("total_codes") or 0),
        int(record.get("updated_div_codes") or 0),
        int(record.get("stale_div_codes") or 0),
        json.dumps(record.get("stale_codes") or [], ensure_ascii=False),
        json.dumps(record.get("errors") or [], ensure_ascii=False),
        round(float(record.get("duration_sec") or 0.0), 2),
        json.dumps(record.get("summary") or {}, ensure_ascii=False),
    )
    try:
        with db._connect() as conn:
            conn.execute(sql, vals)
    except Exception:
        pass


def read_recent_runs(db: DividendDB, limit: int = 10) -> List[Dict[str, Any]]:
    try:
        with db._connect() as conn:
            rows = conn.execute(
                "SELECT trace_id, mode, source_note, started_at, finished_at, status, "
                "total_codes, updated_div_codes, stale_div_codes, stale_codes_json, "
                "errors_json, duration_sec, summary_json "
                "FROM pipeline_runs ORDER BY started_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    except Exception:
        return []
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append({
            "trace_id": r[0], "mode": r[1], "source_note": r[2],
            "started_at": r[3], "finished_at": r[4], "status": r[5],
            "total_codes": r[6], "updated_div_codes": r[7], "stale_div_codes": r[8],
            "stale_codes": json.loads(r[9] or "[]"),
            "errors": json.loads(r[10] or "[]"),
            "duration_sec": r[11],
            "summary": json.loads(r[12] or "{}"),
        })
    return out


def build_data_overview(db: DividendDB, scored_df: Optional[Any] = None) -> Dict[str, Any]:
    """构建只读脱敏的数据能力与运行质量概览（不含任何密钥、Token 或完整 Webhook）。"""
    fy = mask_key_status()
    counts = db.table_row_counts()
    runs = read_recent_runs(db, limit=10)
    last_run = runs[0] if runs else None
    last_trade = db.get_meta("last_trade_date", "-")
    completed = last_completed_trade_date().isoformat()
    stale_snapshot = (last_trade != "-" and last_trade < completed)

    quality_counts = {"ok": 0, "partial": 0, "missing": 0}
    filter_missing_stocks = 0
    if scored_df is not None and not getattr(scored_df, "empty", True):
        if "score_quality" in scored_df.columns:
            vc = scored_df["score_quality"].value_counts().to_dict()
            for k in quality_counts:
                quality_counts[k] = int(vc.get(k, 0))
        if "filter_missing_count" in scored_df.columns:
            filter_missing_stocks = int((scored_df["filter_missing_count"].fillna(0) > 0).sum())

    warnings: List[str] = []
    if not fy["configured"]:
        warnings.append("fuyao_unconfigured_using_akshare")
    if stale_snapshot:
        warnings.append(f"snapshot_behind_completed_trade_date:{last_trade}<{completed}")
    if last_run and last_run["stale_div_codes"] > 0:
        warnings.append(f"dividend_last_good_fallback_count:{last_run['stale_div_codes']}")
    if quality_counts["partial"] + quality_counts["missing"] > 0:
        warnings.append(f"score_incomplete_stocks:{quality_counts['partial'] + quality_counts['missing']}")

    providers = [
        {
            "id": "fuyao",
            "name": "同花顺扶摇 API",
            "configured": fy["configured"],
            "status": "ok" if fy["configured"] else "unconfigured",
            "datasets": ["prices.snapshot", "valuations.snapshot", "financials.statements", "prices.historical", "industry.map"],
            "source_label": fy["source"],
        },
        {
            "id": "akshare",
            "name": "AkShare（同花顺分红/中证指数/新浪兜底）",
            "configured": True,
            "status": "ok" if last_run and last_run["status"] == "ok" else "unknown",
            "datasets": ["dividend.history_fy", "index.constituents", "macro.cn10y_bond", "announcements.notice"],
            "source_label": "免费公开源",
        },
    ]

    datasets = {
        "market_snapshots": {
            "status": "stale" if stale_snapshot else ("ok" if counts.get("market_snapshots", 0) > 0 else "unknown"),
            "last_trade_date": last_trade,
            "expected_completed_date": completed,
            "rows": counts.get("market_snapshots", 0),
        },
        "dividend_history": {
            "status": "degraded" if (last_run and last_run["stale_div_codes"] > 0) else ("ok" if counts.get("dividend_history", 0) > 0 else "unknown"),
            "rows": counts.get("dividend_history", 0),
            "last_run_stale_codes": last_run["stale_div_codes"] if last_run else 0,
        },
        "price_history_cache": {
            "status": "ok" if counts.get("price_history_cache", 0) > 0 else "unknown",
            "rows": counts.get("price_history_cache", 0),
        },
        "financial_annual_cache": {
            "status": "ok" if counts.get("financial_annual_cache", 0) > 0 else "unknown",
            "rows": counts.get("financial_annual_cache", 0),
        },
    }

    return {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "calendar": {"source": calendar_source(), "market_phase": market_phase(), "last_completed_trade_date": completed},
        "providers": providers,
        "datasets": datasets,
        "notifier": mask_notifier_status(),
        "score_quality_counts": quality_counts,
        "filter_missing_stocks": filter_missing_stocks,
        "table_counts": counts,
        "warnings": warnings,
        "recent_runs": runs,
    }
