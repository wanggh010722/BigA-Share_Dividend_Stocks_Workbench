"""红利研究院专业 K 线数据服务（前复权/不复权、日K/周K、MA均线、买点目标价与除权标记）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.database import DividendDB
from src.db_cache import read_price_history
from src.dividend_metrics import strip_code

RANGE_BARS = {"60d": 60, "1y": 252, "3y": 756, "5y": 1260, "all": 5000}


def _clean_num(v: Any, dec: int = 2) -> Optional[float]:
    try:
        if v is None or pd.isna(v):
            return None
        val = float(v)
        return None if (np.isnan(val) or np.isinf(val)) else round(val, dec)
    except (TypeError, ValueError):
        return None


def _resample_weekly(df: pd.DataFrame) -> pd.DataFrame:
    wk = df.copy()
    wk["dt"] = pd.to_datetime(wk["trade_date"], errors="coerce")
    wk = wk.dropna(subset=["dt"]).set_index("dt").sort_index()
    agg = pd.DataFrame({
        "trade_date": wk["trade_date"].resample("W-FRI").last(),
        "open_price": wk["open_price"].resample("W-FRI").first(),
        "high_price": wk["high_price"].resample("W-FRI").max(),
        "low_price": wk["low_price"].resample("W-FRI").min(),
        "close_price": wk["close_price"].resample("W-FRI").last(),
        "volume": wk["volume"].resample("W-FRI").sum(min_count=1),
        "amount": wk["amount"].resample("W-FRI").sum(min_count=1),
    }).dropna(subset=["close_price", "trade_date"])
    return agg.reset_index(drop=True)


def build_kline_payload(
    db: DividendDB,
    code: str,
    stock_row: Dict[str, Any],
    adjust: str = "forward",
    freq: str = "daily",
    range_key: str = "1y",
    custom_target_yield: Optional[float] = None,
) -> Dict[str, Any]:
    pure = strip_code(code)
    adj = "none" if adjust == "none" else "forward"
    frq = "weekly" if freq == "weekly" else "daily"
    rkey = range_key if range_key in RANGE_BARS else "1y"

    px = read_price_history(db, pure, adjust=adj)
    if px.empty:
        return {"code": pure, "adjust": adj, "freq": frq, "range": rkey, "has_ohlcv": False, "bars": [], "div_markers": [], "ref_lines": {}}

    df = px.copy()
    for c in ("open_price", "high_price", "low_price", "close_price", "volume", "amount"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["close_price"]).sort_values("trade_date").reset_index(drop=True)
    has_ohlcv = bool(df["open_price"].notna().sum() >= max(5, int(len(df) * 0.5)))

    # 若旧缓存缺 OHLC，用收盘价安全兜底不崩溃（但明确标 has_ohlcv=False）
    df["open_price"] = df["open_price"].fillna(df["close_price"].shift(1).fillna(df["close_price"]))
    df["high_price"] = df["high_price"].fillna(df[["open_price", "close_price"]].max(axis=1))
    df["low_price"] = df["low_price"].fillna(df[["open_price", "close_price"]].min(axis=1))

    if frq == "weekly":
        df = _resample_weekly(df)

    # 在截断窗口前先算完整均线，确保窗口左端就有真实 MA20/MA60/MA120/MA250
    ma_windows = (5, 20, 60) if frq == "weekly" else (20, 60, 120, 250)
    for w in ma_windows:
        df[f"ma{w}"] = df["close_price"].rolling(w, min_periods=max(2, w // 3)).mean()
    df["pct"] = df["close_price"].pct_change() * 100.0

    # 按周期截取（周线自动折算约 1/5）
    limit = RANGE_BARS[rkey]
    if frq == "weekly":
        limit = max(24, limit // 5)
    view = df.tail(limit).reset_index(drop=True)
    if view.empty:
        return {"code": pure, "adjust": adj, "freq": frq, "range": rkey, "has_ohlcv": has_ohlcv, "bars": [], "div_markers": [], "ref_lines": {}}

    roll_max = view["close_price"].cummax()
    view["dd_pct"] = (view["close_price"] / roll_max - 1.0) * 100.0

    bars: List[Dict[str, Any]] = []
    for _, r in view.iterrows():
        item: Dict[str, Any] = {
            "d": str(r["trade_date"])[:10],
            "o": _clean_num(r["open_price"]),
            "h": _clean_num(r["high_price"]),
            "l": _clean_num(r["low_price"]),
            "c": _clean_num(r["close_price"]),
            "v": _clean_num(r["volume"], 0),
            "pct": _clean_num(r["pct"]),
            "dd": _clean_num(r["dd_pct"]),
        }
        for w in ma_windows:
            item[f"ma{w}"] = _clean_num(r.get(f"ma{w}"))
        bars.append(item)

    # 匹配窗口内的除权除息分红标记
    min_d, max_d = bars[0]["d"], bars[-1]["d"]
    div_df = db.read_dividend_history(pure)
    div_markers: List[Dict[str, Any]] = []
    if not div_df.empty:
        for _, r in div_df.iterrows():
            ex_d = str(r.get("ex_dividend_date") or "")[:10]
            dps = _clean_num(r.get("cash_div_per_share"), 4)
            if ex_d and min_d <= ex_d <= max_d and dps and dps > 0:
                div_markers.append({
                    "date": ex_d, "dps": dps, "year": str(r.get("report_year") or ""),
                    "desc": str(r.get("plan_desc") or ""),
                })

    # 红利参考水平线（动态/自定义目标买点对应价位 + 52周高低）
    dps_fy = _clean_num(stock_row.get("dps_fy") or stock_row.get("dps_ttm"), 4)
    ty = custom_target_yield if custom_target_yield is not None else _clean_num(stock_row.get("effective_target_yield_pct"), 2)
    buy_price = round(dps_fy / (ty / 100.0), 2) if (dps_fy and dps_fy > 0 and ty and ty > 0) else None
    win_1y = df.tail(52 if frq == "weekly" else 252)
    hi_52w = _clean_num(win_1y["high_price"].max()) if not win_1y.empty else None
    lo_52w = _clean_num(win_1y["low_price"].min()) if not win_1y.empty else None

    return {
        "code": pure, "name": stock_row.get("name", pure),
        "adjust": adj, "freq": frq, "range": rkey,
        "has_ohlcv": has_ohlcv,
        "ma_keys": [f"ma{w}" for w in ma_windows],
        "bars": bars,
        "div_markers": div_markers,
        "ref_lines": {
            "buy_target_price": buy_price,
            "buy_target_yield_pct": ty,
            "high_52w": hi_52w,
            "low_52w": lo_52w,
        },
    }
