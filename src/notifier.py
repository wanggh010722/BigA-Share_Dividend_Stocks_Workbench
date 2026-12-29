"""边缘触发轻告警与 7 天持久化冷却去重（仅支持企业微信与飞书 Webhook，绝不泄露完整 URL）。"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import requests

from src.database import DividendDB
from src.trading_calendar import now_cst

logger = logging.getLogger(__name__)
DEFAULT_COOLDOWN_DAYS = 7
EVENT_LABELS = {
    "enter_hit": "新进击球区",
    "exit_hit": "退出击球区",
    "new_flag": "新增硬红旗",
    "clear_flag": "解除硬红旗",
    "dy_rank_break_80": "股息5Y分位破80%",
    "px_rank_drop_20": "股价5Y分位破20%",
    "div_freq_shift": "派息节奏变动",
}


def _quiet_hours_active(now: Optional[datetime] = None) -> bool:
    raw = os.environ.get("ALERT_QUIET_HOURS", "22:00-08:00").strip()
    if not raw or "-" not in raw:
        return False
    try:
        s_str, e_str = raw.split("-", 1)
        sh, sm = (int(x) for x in s_str.split(":"))
        eh, em = (int(x) for x in e_str.split(":"))
        cur = now_cst(now)
        m = cur.hour * 60 + cur.minute
        s_m, e_m = sh * 60 + sm, eh * 60 + em
        if s_m == e_m:
            return False
        return (s_m <= m < e_m) if s_m < e_m else (m >= s_m or m < e_m)
    except ValueError:
        return False


def mask_notifier_status() -> Dict[str, Any]:
    """返回脱敏后的告警渠道状态（严禁回显完整 Webhook URL）。"""
    wechat = bool(os.environ.get("WECHAT_WEBHOOK_URL", "").strip())
    feishu = bool(os.environ.get("FEISHU_WEBHOOK_URL", "").strip())
    return {
        "wechat_configured": wechat,
        "feishu_configured": feishu,
        "any_configured": wechat or feishu,
        "cooldown_days": int(os.environ.get("ALERT_COOLDOWN_DAYS", str(DEFAULT_COOLDOWN_DAYS)) or DEFAULT_COOLDOWN_DAYS),
        "quiet_hours": os.environ.get("ALERT_QUIET_HOURS", "22:00-08:00"),
    }


def _is_cooled(db: DividendDB, dedup_key: str, now_dt: datetime) -> bool:
    with db._connect() as conn:
        row = conn.execute("SELECT cooldown_until FROM alert_deliveries WHERE dedup_key = ?", (dedup_key,)).fetchone()
    if not row or not row[0]:
        return False
    try:
        return now_dt < datetime.strptime(str(row[0])[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False


def _record_delivery(db: DividendDB, dedup_key: str, ev: Dict[str, Any], channel: str, status: str, summary: str, cooldown_days: int) -> None:
    now_dt = datetime.now()
    until = (now_dt + timedelta(days=cooldown_days)).strftime("%Y-%m-%d %H:%M:%S")
    with db._connect() as conn:
        conn.execute(
            "INSERT INTO alert_deliveries (dedup_key, code, event_type, channel, sent_at, cooldown_until, status, summary) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(dedup_key) DO UPDATE SET sent_at=excluded.sent_at, cooldown_until=excluded.cooldown_until, status=excluded.status, summary=excluded.summary",
            (dedup_key, ev.get("code", ""), ev.get("event_type", ""), channel, now_dt.strftime("%Y-%m-%d %H:%M:%S"), until, status, summary[:200]),
        )


def format_alert_markdown(events: List[Dict[str, Any]], trade_date: str) -> str:
    lines = [f"红利研究院 边际异动简报（{trade_date}）", f"共触发 {len(events)} 条状态跃迁："]
    for ev in events[:25]:
        lbl = EVENT_LABELS.get(ev.get("event_type", ""), ev.get("event_type", ""))
        dy = f"{ev['dy_fy_pct']:.2f}%" if ev.get("dy_fy_pct") is not None else "-"
        sc = f"{ev['score']:.1f}" if ev.get("score") is not None else "-"
        lines.append(f"- [{lbl}] {ev.get('name', '')}({ev.get('code', '')}) 股息率 {dy} 五维分 {sc} | {ev.get('details', '')}")
    if len(events) > 25:
        lines.append(f"... 另有 {len(events) - 25} 条请打开工作台查看。")
    lines.append("注：仅供投研观察，不构成投资建议。")
    return "\n".join(lines)


def dispatch_edge_alerts(
    db: DividendDB,
    events: List[Dict[str, Any]],
    trade_date: str,
    dry_run: bool = False,
    cooldown_days: Optional[int] = None,
    ignore_quiet_hours: bool = False,
) -> Dict[str, Any]:
    """筛选未在冷却期内的关键边际事件，按企业微信/飞书 Webhook 推送。"""
    days = int(cooldown_days if cooldown_days is not None else (os.environ.get("ALERT_COOLDOWN_DAYS") or DEFAULT_COOLDOWN_DAYS))
    keep_types = {"enter_hit", "new_flag", "div_freq_shift", "dy_rank_break_80", "px_rank_drop_20"}
    now_dt = datetime.now()
    pending: List[Dict[str, Any]] = []
    skipped_cooldown = 0
    for ev in events:
        if ev.get("event_type") not in keep_types:
            continue
        dkey = f"{ev['code']}:{ev['event_type']}"
        if _is_cooled(db, dkey, now_dt):
            skipped_cooldown += 1
            continue
        pending.append({**ev, "_dedup_key": dkey})

    if not pending:
        return {"ok": True, "status": "no_pending_events", "sent_count": 0, "skipped_cooldown": skipped_cooldown, "preview": ""}

    text = format_alert_markdown(pending, trade_date)
    if dry_run:
        return {"ok": True, "status": "dry_run", "sent_count": 0, "pending_count": len(pending), "skipped_cooldown": skipped_cooldown, "preview": text}
    if not ignore_quiet_hours and _quiet_hours_active():
        return {"ok": True, "status": "quiet_hours_suppressed", "sent_count": 0, "pending_count": len(pending), "skipped_cooldown": skipped_cooldown, "preview": text}

    wechat_url = os.environ.get("WECHAT_WEBHOOK_URL", "").strip()
    feishu_url = os.environ.get("FEISHU_WEBHOOK_URL", "").strip()
    if not wechat_url and not feishu_url:
        return {"ok": True, "status": "unconfigured", "sent_count": 0, "pending_count": len(pending), "skipped_cooldown": skipped_cooldown, "preview": text}

    results: Dict[str, str] = {}
    any_ok = False
    if wechat_url:
        try:
            r = requests.post(wechat_url, json={"msgtype": "markdown", "markdown": {"content": text}}, timeout=10)
            ok = r.status_code == 200 and (r.json().get("errcode", 0) == 0)
            results["wechat"] = "ok" if ok else f"http_{r.status_code}"
            any_ok = any_ok or ok
        except Exception as exc:
            results["wechat"] = type(exc).__name__
            logger.warning("企业微信推送异常: %s", type(exc).__name__)
    if feishu_url:
        try:
            r = requests.post(feishu_url, json={"msg_type": "text", "content": {"text": text}}, timeout=10)
            ok = r.status_code == 200 and (r.json().get("code", r.json().get("StatusCode", 0)) == 0)
            results["feishu"] = "ok" if ok else f"http_{r.status_code}"
            any_ok = any_ok or ok
        except Exception as exc:
            results["feishu"] = type(exc).__name__
            logger.warning("飞书推送异常: %s", type(exc).__name__)

    if any_ok:
        for ev in pending:
            _record_delivery(db, ev["_dedup_key"], ev, ",".join(results.keys()), "sent", ev.get("details", ""), days)
    return {
        "ok": any_ok, "status": "sent" if any_ok else "failed",
        "sent_count": len(pending) if any_ok else 0,
        "skipped_cooldown": skipped_cooldown, "channels": results, "preview": text,
    }
