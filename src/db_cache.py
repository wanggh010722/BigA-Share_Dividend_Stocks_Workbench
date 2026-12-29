"""SQLite 历史缓存与指数成分读写助手（支持完整三表科目与 OHLCV 日 K 缓存）。"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Iterable, List, Optional

import pandas as pd

from src.database import DividendDB

ANNUAL_FIELDS = (
    "operating_income", "operating_costs", "operating_profit",
    "sales_fee", "manage_fee", "rd_fee", "interest_expense",
    "parent_net_profit", "basic_eps", "ocf", "capex", "fcf",
    "invest_cf", "finance_cf", "div_interest_cash",
    "cash_on_hand", "accounts_receivable", "current_assets",
    "assets_total", "total_debt", "holder_equity",
    "official_wroe", "official_deduct_wroe", "official_debt_ratio",
)


def upsert_financial_annual(db: DividendDB, rows: List[Dict]) -> int:
    if not rows:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cols = ["code", "fiscal_year", *ANNUAL_FIELDS, "updated_at"]
    placeholders = ", ".join(["?"] * len(cols))
    updates = ", ".join(
        f"{c}=COALESCE(excluded.{c}, financial_annual_cache.{c})" for c in ANNUAL_FIELDS
    ) + ", updated_at=excluded.updated_at"
    sql = (
        f"INSERT INTO financial_annual_cache ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(code, fiscal_year) DO UPDATE SET {updates}"
    )
    vals = [
        (str(r["code"]).zfill(6), int(r["fiscal_year"]), *[r.get(c) for c in ANNUAL_FIELDS], now)
        for r in rows
    ]
    with db._connect() as conn:
        conn.executemany(sql, vals)
    return len(vals)


def read_financial_annual(db: DividendDB, code: Optional[str] = None) -> pd.DataFrame:
    with db._connect() as conn:
        if code:
            return pd.read_sql_query(
                "SELECT * FROM financial_annual_cache WHERE code = ? ORDER BY fiscal_year DESC",
                conn, params=(str(code).zfill(6),),
            )
        return pd.read_sql_query("SELECT * FROM financial_annual_cache ORDER BY code, fiscal_year DESC", conn)


def get_cached_indicator_map(db: DividendDB, codes: Iterable[str]) -> Dict[tuple[str, int], Dict[str, float]]:
    c_list = [str(c).zfill(6) for c in codes]
    if not c_list:
        return {}
    df = read_financial_annual(db)
    if df.empty:
        return {}
    df = df[df["code"].isin(c_list) & df["official_wroe"].notna()]
    return {
        (str(r["code"]).zfill(6), int(r["fiscal_year"])): {
            "official_wroe": float(r["official_wroe"]),
            "official_deduct_wroe": float(r["official_deduct_wroe"]) if pd.notna(r["official_deduct_wroe"]) else None,
            "official_debt_ratio": float(r["official_debt_ratio"]) if pd.notna(r["official_debt_ratio"]) else None,
        }
        for _, r in df.iterrows()
    }


def upsert_price_history(db: DividendDB, rows: List[Dict], adjust: str = "forward") -> int:
    """写入日 K（支持完整 OHLCV，若仅提供 close_price 亦兼容，保留已有非空 OHLCV）。"""
    if not rows:
        return 0
    sql = """
    INSERT INTO price_history_cache (
        code, trade_date, close_price, adjust, open_price, high_price, low_price, volume, amount
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(code, trade_date, adjust) DO UPDATE SET
        close_price=excluded.close_price,
        open_price=COALESCE(excluded.open_price, price_history_cache.open_price),
        high_price=COALESCE(excluded.high_price, price_history_cache.high_price),
        low_price=COALESCE(excluded.low_price, price_history_cache.low_price),
        volume=COALESCE(excluded.volume, price_history_cache.volume),
        amount=COALESCE(excluded.amount, price_history_cache.amount)
    """
    def _num(v):
        if v is None:
            return None
        try:
            f = float(v)
            return None if pd.isna(f) else f
        except (TypeError, ValueError):
            return None

    vals = [
        (
            str(r["code"]).zfill(6),
            str(r["trade_date"])[:10],
            float(r["close_price"]),
            adjust,
            _num(r.get("open_price")),
            _num(r.get("high_price")),
            _num(r.get("low_price")),
            _num(r.get("volume")),
            _num(r.get("amount")),
        )
        for r in rows
    ]
    with db._connect() as conn:
        conn.executemany(sql, vals)
    return len(vals)


def read_price_history(db: DividendDB, code: Optional[str] = None, adjust: str = "forward") -> pd.DataFrame:
    with db._connect() as conn:
        if code:
            return pd.read_sql_query(
                "SELECT code, trade_date, open_price, high_price, low_price, close_price, volume, amount "
                "FROM price_history_cache WHERE code = ? AND adjust = ? ORDER BY trade_date",
                conn, params=(str(code).zfill(6), adjust),
            )
        return pd.read_sql_query(
            "SELECT code, trade_date, open_price, high_price, low_price, close_price, volume, amount "
            "FROM price_history_cache WHERE adjust = ? ORDER BY code, trade_date",
            conn, params=(adjust,),
        )


def replace_index_membership(db: DividendDB, index_code: str, df: pd.DataFrame, as_of_date: str) -> int:
    if df.empty:
        return 0
    rows = [(index_code, str(r["code"]).zfill(6), str(r.get("name", "")), as_of_date) for _, r in df.iterrows()]
    with db._connect() as conn:
        conn.execute("DELETE FROM index_membership WHERE index_code = ?", (index_code,))
        conn.executemany(
            "INSERT INTO index_membership (index_code, code, name, as_of_date) VALUES (?, ?, ?, ?)", rows
        )
    return len(rows)


def read_index_membership(db: DividendDB, index_code: Optional[str] = None) -> pd.DataFrame:
    with db._connect() as conn:
        if index_code:
            return pd.read_sql_query("SELECT * FROM index_membership WHERE index_code = ? ORDER BY code", conn, params=(index_code,))
        return pd.read_sql_query("SELECT * FROM index_membership ORDER BY index_code, code", conn)
