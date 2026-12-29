"""基于历史快照的边际异动检测与冻结信号事件持久化。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.database import DividendDB
from src.db_cache import read_price_history
from src.dividend_metrics import strip_code
from src.screener import RULE_VERSION, DividendScreener


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None or pd.isna(v):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _latest_px_fwd(db: DividendDB, code: str, as_of_date: str) -> Optional[float]:
    px = read_price_history(db, code, adjust="forward")
    if px.empty:
        return None
    sub = px[px["trade_date"].astype(str).str[:10] <= str(as_of_date)[:10]]
    if sub.empty:
        return None
    return _safe_float(sub.iloc[-1]["close_price"])


def compute_snapshot_diff(
    db: DividendDB,
    current_scored: pd.DataFrame,
    rules: Dict[str, Any],
) -> Dict[str, Any]:
    """对比当前合并池与上一快照日期，输出边际异动列表及每只股票相对上期的变化字段。"""
    dates = db.read_snapshot_dates(limit=10)
    if current_scored.empty:
        return {"has_baseline": False, "current_date": "-", "prev_date": "-", "events": [], "by_code": {}}

    if "trade_date" in current_scored.columns and current_scored["trade_date"].notna().any():
        cur_date = str(current_scored["trade_date"].dropna().max())[:10]
    else:
        cur_date = dates[0] if dates else "-"
    prev_candidates = [d for d in dates if d < cur_date]
    prev_date = prev_candidates[0] if prev_candidates else ""

    prev_map: Dict[str, pd.Series] = {}
    if prev_date:
        prev_raw = db.read_snapshots_by_date(prev_date)
        if not prev_raw.empty:
            prev_raw["code"] = prev_raw["code"].apply(strip_code)
            wl = db.read_watchlist()
            if not wl.empty:
                wl["code"] = wl["code"].apply(strip_code)
                extra_cols = [c for c in wl.columns if c not in ("name",)]
                prev_raw = prev_raw.merge(wl[extra_cols], on="code", how="left")
            prev_scored = DividendScreener(rules).score_dataframe(prev_raw)
            for _, r in prev_scored.iterrows():
                prev_map[strip_code(r["code"])] = r

    events: List[Dict[str, Any]] = []
    by_code: Dict[str, Dict[str, Any]] = {}

    for _, r in current_scored.iterrows():
        code = strip_code(r["code"])
        name = str(r.get("name") or code)
        cur_sig = str(r.get("action_signal") or "")
        cur_flags = int(r.get("red_flag_count") or 0)
        cur_dy = _safe_float(r.get("dy_fy_pct"))
        cur_score = _safe_float(r.get("score"))
        cur_dy_rk = _safe_float(r.get("dy_pct_rank_5y"))
        cur_px_rk = _safe_float(r.get("px_pct_rank_5y"))
        cur_freq = str(r.get("div_freq_shift") or "")

        prev = prev_map.get(code)
        if prev is None:
            by_code[code] = {"has_baseline": False, "is_changed": False, "change_tags": [], "score_delta": None, "dy_delta_pct": None}
            continue

        prev_sig = str(prev.get("action_signal") or "")
        prev_flags = int(prev.get("red_flag_count") or 0)
        prev_dy = _safe_float(prev.get("dy_fy_pct"))
        prev_score = _safe_float(prev.get("score"))
        prev_dy_rk = _safe_float(prev.get("dy_pct_rank_5y"))
        prev_px_rk = _safe_float(prev.get("px_pct_rank_5y"))
        prev_freq = str(prev.get("div_freq_shift") or "")

        tags: List[str] = []
        base_ev = {
            "code": code, "name": name, "event_date": cur_date,
            "rule_version": str(r.get("rule_version") or RULE_VERSION),
            "price": _safe_float(r.get("price")),
            "dy_fy_pct": cur_dy, "dy_pct_rank_5y": cur_dy_rk, "px_pct_rank_5y": cur_px_rk,
            "score": cur_score, "score_quality": str(r.get("score_quality") or "unknown"),
            "red_flags": str(r.get("red_flags") or ""),
        }

        if "击球区" in cur_sig and "击球区" not in prev_sig:
            tags.append("新进击球区")
            events.append({**base_ev, "event_type": "enter_hit", "details": f"{prev_sig} -> {cur_sig}"})
        elif "击球区" not in cur_sig and "击球区" in prev_sig:
            tags.append("退出击球区")
            events.append({**base_ev, "event_type": "exit_hit", "details": f"{prev_sig} -> {cur_sig}"})

        if cur_flags > prev_flags:
            tags.append("新增红旗")
            events.append({**base_ev, "event_type": "new_flag", "details": f"红旗数 {prev_flags} -> {cur_flags}：{r.get('red_flags', '')}"})
        elif cur_flags < prev_flags:
            tags.append("解除红旗")
            events.append({**base_ev, "event_type": "clear_flag", "details": f"红旗数 {prev_flags} -> {cur_flags}"})

        if cur_dy_rk is not None and prev_dy_rk is not None and cur_dy_rk >= 80.0 and prev_dy_rk < 80.0:
            tags.append("股息分位破80%")
            events.append({**base_ev, "event_type": "dy_rank_break_80", "details": f"股息5Y分位 {prev_dy_rk:.1f}% -> {cur_dy_rk:.1f}%"})
        if cur_px_rk is not None and prev_px_rk is not None and cur_px_rk <= 20.0 and prev_px_rk > 20.0:
            tags.append("股价分位破20%")
            events.append({**base_ev, "event_type": "px_rank_drop_20", "details": f"股价5Y分位 {prev_px_rk:.1f}% -> {cur_px_rk:.1f}%"})
        if cur_freq and prev_freq and cur_freq != prev_freq and "稳定" not in cur_freq:
            tags.append("派息节奏变化")
            events.append({**base_ev, "event_type": "div_freq_shift", "details": f"{prev_freq} -> {cur_freq}"})

        score_delta = round(cur_score - prev_score, 1) if (cur_score is not None and prev_score is not None) else None
        dy_delta = round(cur_dy - prev_dy, 2) if (cur_dy is not None and prev_dy is not None) else None
        by_code[code] = {
            "has_baseline": True,
            "is_changed": bool(tags),
            "change_tags": tags,
            "prev_signal": prev_sig,
            "score_delta": score_delta,
            "dy_delta_pct": dy_delta,
        }

    return {
        "has_baseline": bool(prev_date),
        "current_date": cur_date,
        "prev_date": prev_date or "-",
        "events": events,
        "by_code": by_code,
    }


def persist_signal_events(db: DividendDB, events: List[Dict[str, Any]]) -> int:
    """幂等写入边际信号事件并冻结当时前复权价与规则版本（不覆盖已有历史记录）。"""
    if not events:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sql = """
    INSERT OR IGNORE INTO signal_events (
        code, name, event_date, event_type, rule_version, price, px_fwd,
        dy_fy_pct, dy_pct_rank_5y, px_pct_rank_5y, score, score_quality,
        red_flags, details, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    rows: List[Tuple[Any, ...]] = []
    for ev in events:
        px_fwd = ev.get("px_fwd")
        if px_fwd is None:
            px_fwd = _latest_px_fwd(db, ev["code"], ev["event_date"])
        rows.append((
            ev["code"], ev.get("name", ""), ev["event_date"], ev["event_type"],
            ev.get("rule_version", RULE_VERSION), ev.get("price"), px_fwd,
            ev.get("dy_fy_pct"), ev.get("dy_pct_rank_5y"), ev.get("px_pct_rank_5y"),
            ev.get("score"), ev.get("score_quality", "unknown"),
            ev.get("red_flags", ""), ev.get("details", ""), now,
        ))
    with db._connect() as conn:
        before = conn.total_changes
        conn.executemany(sql, rows)
        return int(conn.total_changes - before)


def seed_initial_signal_baseline(db: DividendDB, current_scored: pd.DataFrame) -> int:
    """若 signal_events 为空，为当前击球区和红旗标的建立首日冻结基线（供后续 30~365 天后验评估）。"""
    counts = db.table_row_counts()
    if counts.get("signal_events", 0) > 0 or current_scored.empty:
        return 0
    cur_date = str(current_scored["trade_date"].dropna().max())[:10] if "trade_date" in current_scored.columns and current_scored["trade_date"].notna().any() else datetime.now().strftime("%Y-%m-%d")
    seeds: List[Dict[str, Any]] = []
    for _, r in current_scored.iterrows():
        sig = str(r.get("action_signal") or "")
        ev_type = "enter_hit" if "击球区" in sig else ("new_flag" if int(r.get("red_flag_count") or 0) > 0 else "")
        if not ev_type:
            continue
        seeds.append({
            "code": strip_code(r["code"]), "name": str(r.get("name") or ""),
            "event_date": cur_date, "event_type": ev_type,
            "rule_version": str(r.get("rule_version") or RULE_VERSION),
            "price": _safe_float(r.get("price")),
            "dy_fy_pct": _safe_float(r.get("dy_fy_pct")),
            "dy_pct_rank_5y": _safe_float(r.get("dy_pct_rank_5y")),
            "px_pct_rank_5y": _safe_float(r.get("px_pct_rank_5y")),
            "score": _safe_float(r.get("score")),
            "score_quality": str(r.get("score_quality") or "unknown"),
            "red_flags": str(r.get("red_flags") or ""),
            "details": "首日冻结基线快照",
        })
    return persist_signal_events(db, seeds)


def read_stock_timeline(db: DividendDB, code: str, limit: int = 20) -> Dict[str, Any]:
    """读取单股历史快照演变及冻结信号事件。"""
    pure = strip_code(code)
    hist_df = db.read_stock_snapshot_history(pure, limit=limit)
    snaps = []
    if not hist_df.empty:
        for _, r in hist_df.iterrows():
            snaps.append({
                "snapshot_date": str(r.get("snapshot_date") or ""),
                "price": _safe_float(r.get("price")),
                "dy_fy_pct": _safe_float(r.get("dy_fy_pct")),
                "dy_pct_rank_5y": _safe_float(r.get("dy_pct_rank_5y")),
                "px_pct_rank_5y": _safe_float(r.get("px_pct_rank_5y")),
                "official_roe_pct": _safe_float(r.get("official_roe_pct")),
                "pe_ttm": _safe_float(r.get("pe_ttm")),
                "red_flag_count": None,
            })
    events: List[Dict[str, Any]] = []
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT id, event_date, event_type, rule_version, price, dy_fy_pct, score, score_quality, details "
            "FROM signal_events WHERE code = ? ORDER BY event_date DESC, id DESC LIMIT ?",
            (pure, int(limit)),
        ).fetchall()
        for r in rows:
            events.append({
                "id": r[0], "event_date": r[1], "event_type": r[2], "rule_version": r[3],
                "price": r[4], "dy_fy_pct": r[5], "score": r[6], "score_quality": r[7], "details": r[8],
            })
    return {"snapshots": snaps, "events": events}
