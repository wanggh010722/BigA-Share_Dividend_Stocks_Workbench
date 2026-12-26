"""SQLite 历史缓存与指数成分读写助手（避免重复消耗扶摇 API 配额）。"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Iterable, List, Optional

import pandas as pd

from src.database import DividendDB


def upsert_financial_annual(db: DividendDB, rows: List[Dict]) -> int:
    if not rows:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sql = """
    INSERT INTO financial_annual_cache (
        code, fiscal_year, operating_income, parent_net_profit, basic_eps,
        ocf, capex, fcf, cash_on_hand, assets_total, total_debt, holder_equity,
        official_wroe, official_deduct_wroe, official_debt_ratio, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(code, fiscal_year) DO UPDATE SET
        operating_income=COALESCE(excluded.operating_income, financial_annual_cache.operating_income),
        parent_net_profit=COALESCE(excluded.parent_net_profit, financial_annual_cache.parent_net_profit),
        basic_eps=COALESCE(excluded.basic_eps, financial_annual_cache.basic_eps),
        ocf=COALESCE(excluded.ocf, financial_annual_cache.ocf),
        capex=COALESCE(excluded.capex, financial_annual_cache.capex),
        fcf=COALESCE(excluded.fcf, financial_annual_cache.fcf),
        cash_on_hand=COALESCE(excluded.cash_on_hand, financial_annual_cache.cash_on_hand),
        assets_total=COALESCE(excluded.assets_total, financial_annual_cache.assets_total),
        total_debt=COALESCE(excluded.total_debt, financial_annual_cache.total_debt),
        holder_equity=COALESCE(excluded.holder_equity, financial_annual_cache.holder_equity),
        official_wroe=COALESCE(excluded.official_wroe, financial_annual_cache.official_wroe),
        official_deduct_wroe=COALESCE(excluded.official_deduct_wroe, financial_annual_cache.official_deduct_wroe),
        official_debt_ratio=COALESCE(excluded.official_debt_ratio, financial_annual_cache.official_debt_ratio),
        updated_at=excluded.updated_at
    """
    vals = [
        (
            str(r["code"]).zfill(6), int(r["fiscal_year"]),
            r.get("operating_income"), r.get("parent_net_profit"), r.get("basic_eps"),
            r.get("ocf"), r.get("capex"), r.get("fcf"), r.get("cash_on_hand"),
            r.get("assets_total"), r.get("total_debt"), r.get("holder_equity"),
            r.get("official_wroe"), r.get("official_deduct_wroe"), r.get("official_debt_ratio"),
            now,
        )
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
    if not rows:
        return 0
    sql = """
    INSERT INTO price_history_cache (code, trade_date, close_price, adjust)
    VALUES (?, ?, ?, ?)
    ON CONFLICT(code, trade_date, adjust) DO UPDATE SET close_price=excluded.close_price
    """
    vals = [(str(r["code"]).zfill(6), str(r["trade_date"])[:10], float(r["close_price"]), adjust) for r in rows]
    with db._connect() as conn:
        conn.executemany(sql, vals)
    return len(vals)


def read_price_history(db: DividendDB, code: Optional[str] = None, adjust: str = "forward") -> pd.DataFrame:
    with db._connect() as conn:
        if code:
            return pd.read_sql_query(
                "SELECT code, trade_date, close_price FROM price_history_cache WHERE code = ? AND adjust = ? ORDER BY trade_date",
                conn, params=(str(code).zfill(6), adjust),
            )
        return pd.read_sql_query(
            "SELECT code, trade_date, close_price FROM price_history_cache WHERE adjust = ? ORDER BY code, trade_date",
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
