"""红利决策信号中长周期后验校验（30/90/180/365 天含息总回报 + MAE + 次年 DPS 变化）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.database import DividendDB
from src.db_cache import read_price_history

HORIZONS = (30, 90, 180, 365)
MIN_COMPLETED_SAMPLES = 30  # 对齐 DSA 保守样本门槛：不足 30 条不输出统计胜率结论


def _annual_dps_map(db: DividendDB, code: str) -> Dict[int, float]:
    dh = db.read_dividend_history(code)
    if dh.empty:
        return {}
    dh = dh.copy()
    dh["yr"] = pd.to_numeric(dh["report_year"], errors="coerce")
    dh["dps"] = pd.to_numeric(dh["cash_div_per_share"], errors="coerce")
    dh = dh.dropna(subset=["yr", "dps"])
    if dh.empty:
        return {}
    return {int(k): float(v) for k, v in dh.groupby("yr")["dps"].sum().items()}


def evaluate_signal_outcomes(db: DividendDB, as_of: Optional[date] = None) -> int:
    """对尚未评估或未完成的信号事件回算 30/90/180/365 天含息表现与次年派息变化。"""
    today = as_of or date.today()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db._connect() as conn:
        events = conn.execute(
            "SELECT id, code, event_date, event_type, px_fwd FROM signal_events ORDER BY id"
        ).fetchall()
    if not events:
        return 0

    px_cache: Dict[str, pd.DataFrame] = {}
    dps_cache: Dict[str, Dict[int, float]] = {}
    upserts = []

    for ev_id, code, ev_date_str, ev_type, base_px_fwd in events:
        try:
            ev_dt = date.fromisoformat(str(ev_date_str)[:10])
        except ValueError:
            continue
        if code not in px_cache:
            px = read_price_history(db, code, adjust="forward")
            if not px.empty:
                px = px.copy()
                px["dt"] = pd.to_datetime(px["trade_date"], errors="coerce").dt.date
                px["close_price"] = pd.to_numeric(px["close_price"], errors="coerce")
                px = px.dropna(subset=["dt", "close_price"]).sort_values("dt")
            px_cache[code] = px
        if code not in dps_cache:
            dps_cache[code] = _annual_dps_map(db, code)

        px = px_cache[code]
        start_px = float(base_px_fwd) if (base_px_fwd is not None and float(base_px_fwd) > 0) else None
        if start_px is None and not px.empty:
            s_rows = px[px["dt"] <= ev_dt]
            if not s_rows.empty:
                start_px = float(s_rows.iloc[-1]["close_price"])

        dmap = dps_cache[code]
        base_yr, next_yr = ev_dt.year - 1, ev_dt.year
        dps_chg = None
        if base_yr in dmap and next_yr in dmap and dmap[base_yr] > 0:
            dps_chg = round((dmap[next_yr] / dmap[base_yr] - 1.0) * 100.0, 2)

        for h in HORIZONS:
            target_dt = ev_dt + timedelta(days=h)
            if today < target_dt:
                upserts.append((ev_id, h, "unable", "window_not_matured", "", None, None, dps_chg, now_str))
                continue
            if start_px is None or start_px <= 0 or px.empty:
                upserts.append((ev_id, h, "unable", "missing_price_history", "", None, None, dps_chg, now_str))
                continue
            fwd = px[(px["dt"] > ev_dt) & (px["dt"] <= target_dt + timedelta(days=7))]
            after_target = px[px["dt"] >= target_dt]
            if fwd.empty or after_target.empty:
                upserts.append((ev_id, h, "unable", "insufficient_forward_bars", "", None, None, dps_chg, now_str))
                continue
            end_row = after_target.iloc[0]
            end_px = float(end_row["close_price"])
            ret_pct = round((end_px / start_px - 1.0) * 100.0, 2)
            win = px[(px["dt"] > ev_dt) & (px["dt"] <= end_row["dt"])]
            if ev_type == "new_flag":
                mae = round(max(0.0, (float(win["close_price"].max()) / start_px - 1.0) * 100.0), 2) if not win.empty else 0.0
            else:
                mae = round(max(0.0, (1.0 - float(win["close_price"].min()) / start_px) * 100.0), 2) if not win.empty else 0.0
            upserts.append((ev_id, h, "ok", "", str(end_row["dt"]), ret_pct, mae, dps_chg, now_str))

    sql = """
    INSERT INTO signal_outcomes (
        event_id, horizon_days, eval_status, unable_reason, eval_date,
        total_return_pct, mae_pct, next_fy_dps_change_pct, evaluated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(event_id, horizon_days) DO UPDATE SET
        eval_status=excluded.eval_status, unable_reason=excluded.unable_reason,
        eval_date=excluded.eval_date, total_return_pct=excluded.total_return_pct,
        mae_pct=excluded.mae_pct, next_fy_dps_change_pct=excluded.next_fy_dps_change_pct,
        evaluated_at=excluded.evaluated_at
    """
    with db._connect() as conn:
        conn.executemany(sql, upserts)
    return len(upserts)


def get_outcomes_summary(db: DividendDB, limit_events: int = 80) -> Dict[str, Any]:
    """汇总冻结信号列表及 30/90/180/365 天后验统计（严格执行 >=30 样本门槛）。"""
    with db._connect() as conn:
        ev_rows = conn.execute(
            "SELECT id, code, name, event_date, event_type, rule_version, price, dy_fy_pct, "
            "dy_pct_rank_5y, px_pct_rank_5y, score, score_quality, red_flags, details "
            "FROM signal_events ORDER BY event_date DESC, id DESC LIMIT ?",
            (int(limit_events),),
        ).fetchall()
        out_rows = conn.execute(
            "SELECT e.event_type, o.horizon_days, o.eval_status, o.total_return_pct, o.mae_pct, o.next_fy_dps_change_pct "
            "FROM signal_outcomes o JOIN signal_events e ON o.event_id = e.id"
        ).fetchall()

    events = [
        {
            "id": r[0], "code": r[1], "name": r[2], "event_date": r[3], "event_type": r[4],
            "rule_version": r[5], "price": r[6], "dy_fy_pct": r[7], "dy_pct_rank_5y": r[8],
            "px_pct_rank_5y": r[9], "score": r[10], "score_quality": r[11], "red_flags": r[12], "details": r[13],
        }
        for r in ev_rows
    ]

    buckets: Dict[tuple[str, int], List[tuple]] = {}
    for ev_t, h, st, ret, mae, dps_c in out_rows:
        buckets.setdefault((ev_t, int(h)), []).append((st, ret, mae, dps_c))

    stats = []
    for (ev_t, h), items in sorted(buckets.items()):
        completed = [x for x in items if x[0] == "ok" and x[1] is not None]
        n_comp = len(completed)
        sufficient = n_comp >= MIN_COMPLETED_SAMPLES
        avg_ret = round(float(np.mean([x[1] for x in completed])), 2) if sufficient else None
        avg_mae = round(float(np.mean([x[2] for x in completed if x[2] is not None])), 2) if sufficient else None
        pos_rate = round(float(np.mean([100.0 if x[1] > 0 else 0.0 for x in completed])), 1) if sufficient else None
        dps_valid = [x[3] for x in completed if x[3] is not None]
        no_cut_rate = round(float(np.mean([100.0 if v >= -1.0 else 0.0 for v in dps_valid])), 1) if (sufficient and len(dps_valid) >= MIN_COMPLETED_SAMPLES) else None
        stats.append({
            "event_type": ev_t,
            "horizon_days": h,
            "total_samples": len(items),
            "completed_samples": n_comp,
            "unable_samples": len(items) - n_comp,
            "sample_sufficient": sufficient,
            "note": "" if sufficient else f"已完成样本 {n_comp}/{MIN_COMPLETED_SAMPLES}，样本不足，仅供观察",
            "avg_total_return_pct": avg_ret,
            "positive_return_rate_pct": pos_rate,
            "avg_mae_pct": avg_mae,
            "next_fy_no_cut_rate_pct": no_cut_rate,
        })

    return {"min_completed_samples": MIN_COMPLETED_SAMPLES, "events": events, "stats": stats}
