"""A 股交易日历与市场阶段工具（优先 exchange_calendars XSHG，未安装回退内置法定假日表）。"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import Iterable, List, Optional, Set, Tuple

from src.config_loader import CONFIG_DIR
from src.dividend_metrics import CST

logger = logging.getLogger(__name__)
HOLIDAY_FILE = CONFIG_DIR / "cn_holidays.json"
MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(15, 0)
SETTLE_BUFFER = time(15, 10)  # 预留收盘集合竞价后行情定稿缓冲


@lru_cache(maxsize=1)
def _load_xshg_calendar():
    try:
        import exchange_calendars as xcals  # type: ignore

        return xcals.get_calendar("XSHG")
    except Exception:
        return None


@lru_cache(maxsize=1)
def _load_holiday_set() -> Tuple[Set[str], Set[int]]:
    if not HOLIDAY_FILE.exists():
        return set(), set()
    try:
        data = json.loads(HOLIDAY_FILE.read_text(encoding="utf-8"))
        hol_map = data.get("holidays") or {}
        days: Set[str] = set()
        years: Set[int] = set()
        for y_str, items in hol_map.items():
            if str(y_str).isdigit():
                years.add(int(y_str))
            for d in items or []:
                days.add(str(d)[:10])
        return days, years
    except Exception as exc:
        logger.warning("读取 A 股假日表失败，退回工作日判断: %s", exc)
        return set(), set()


def calendar_source() -> str:
    cal = _load_xshg_calendar()
    if cal is not None:
        return "exchange_calendars(XSHG)"
    _, years = _load_holiday_set()
    if years:
        return f"cn_holidays.json({min(years)}-{max(years)})"
    return "weekday_only_fallback"


def now_cst(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(CST)
    if now.tzinfo is None:
        return now.replace(tzinfo=CST)
    return now.astimezone(CST)


def is_trading_day(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    cal = _load_xshg_calendar()
    if cal is not None:
        try:
            ts = f"{d.isoformat()}"
            if cal.first_session.date() <= d <= cal.last_session.date():
                return bool(cal.is_session(ts))
        except Exception:
            pass
    holidays, _ = _load_holiday_set()
    return d.isoformat() not in holidays


def market_phase(now: Optional[datetime] = None) -> str:
    dt = now_cst(now)
    if not is_trading_day(dt.date()):
        return "non_trading"
    t = dt.timetz().replace(tzinfo=None)
    if t < MARKET_OPEN:
        return "premarket"
    if t < SETTLE_BUFFER:
        return "intraday"
    return "postmarket"


def previous_trading_day(d: date) -> date:
    cur = d - timedelta(days=1)
    for _ in range(30):
        if is_trading_day(cur):
            return cur
        cur -= timedelta(days=1)
    return d - timedelta(days=1)


def last_completed_trade_date(now: Optional[datetime] = None) -> date:
    """返回截至当前北京时间最近一个已收盘定稿的 A 股交易日（盘中不返回当日）。"""
    dt = now_cst(now)
    phase = market_phase(dt)
    if phase == "postmarket":
        return dt.date()
    return previous_trading_day(dt.date())


def next_trading_day(d: date) -> date:
    cur = d + timedelta(days=1)
    for _ in range(30):
        if is_trading_day(cur):
            return cur
        cur += timedelta(days=1)
    return d + timedelta(days=1)


def add_trading_days(d: date, n: int) -> date:
    cur = d
    step = 1 if n >= 0 else -1
    rem = abs(int(n))
    while rem > 0:
        cur += timedelta(days=step)
        if is_trading_day(cur):
            rem -= 1
    return cur


def expected_trade_dates(start_date: date, end_date: date) -> List[str]:
    if end_date < start_date:
        return []
    cal = _load_xshg_calendar()
    if cal is not None:
        try:
            if start_date >= cal.first_session.date() and end_date <= cal.last_session.date():
                sessions = cal.sessions_in_range(start_date.isoformat(), end_date.isoformat())
                return [s.strftime("%Y-%m-%d") for s in sessions]
        except Exception:
            pass
    out: List[str] = []
    cur = start_date
    while cur <= end_date:
        if is_trading_day(cur):
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def find_interior_gaps(actual_dates: Iterable[str], max_gap_dates: int = 500) -> List[str]:
    """检测已有日 K 序列首尾之间的缺失交易日（容许停牌少数日，用于诊断与定向回补）。"""
    clean = sorted({str(d)[:10] for d in actual_dates if d and len(str(d)) >= 10})
    if len(clean) < 2:
        return []
    try:
        s_dt = date.fromisoformat(clean[0])
        e_dt = date.fromisoformat(clean[-1])
    except ValueError:
        return []
    actual_set = set(clean)
    expected = expected_trade_dates(s_dt, e_dt)
    gaps = [d for d in expected if d not in actual_set]
    return gaps[:max_gap_dates]


def is_cache_fresh(cached_max_date: date, now: Optional[datetime] = None) -> bool:
    """判断本地日 K / 快照是否已覆盖最近一个已收盘交易日（节假日长假不再误报过期）。"""
    return cached_max_date >= last_completed_trade_date(now)


def trading_days_between(d1: date, d2: date) -> int:
    if d2 == d1:
        return 0
    if d2 < d1:
        return -len(expected_trade_dates(d2 + timedelta(days=1), d1))
    return len(expected_trade_dates(d1 + timedelta(days=1), d2))
