"""SQLite 本地红利数仓管理器（V2：支持自动列迁移、双轨分红、历史缓存与分红现金流台账）。"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from src.config_loader import DB_PATH

SNAPSHOT_EXTRA_COLS: Dict[str, str] = {
    "dps_ttm": "REAL",
    "dividend_basis": "TEXT",
    "roe_avg_3y_pct": "REAL",
    "list_date": "TEXT",
    "data_source": "TEXT",
    "mcap_basis": "TEXT",
    # V2 新增字段
    "trade_date": "TEXT",
    "div_fy_year": "INTEGER",
    "dps_fy": "REAL",
    "dy_fy_pct": "REAL",
    "payout_fy_pct": "REAL",
    "dps_365d": "REAL",
    "dy_365d_pct": "REAL",
    "div_freq_shift": "TEXT",
    "dps_cagr_5y_pct": "REAL",
    "dps_no_cut_ratio_5y": "REAL",
    "official_roe_pct": "REAL",
    "official_deduct_roe_pct": "REAL",
    "official_roe_avg_3y_pct": "REAL",
    "latest_report_period": "TEXT",
    "revenue_yoy_pct": "REAL",
    "fcf_3y_to_div_3y": "REAL",
    "cash_to_div_years": "REAL",
    "dy_pct_rank_5y": "REAL",
    "pe_pct_rank_5y": "REAL",
    "pb_pct_rank_5y": "REAL",
    "in_csi_div": "INTEGER",
    "in_low_vol": "INTEGER",
    "ps_ttm": "REAL",
    "pcf_ttm": "REAL",
    # V3 合并池与 1/3/5 年双分位及拓展指标
    "in_core_pool": "INTEGER",
    "px_pct_rank_1y": "REAL",
    "px_pct_rank_3y": "REAL",
    "px_pct_rank_5y": "REAL",
    "dy_pct_rank_1y": "REAL",
    "dy_pct_rank_3y": "REAL",
    "pe_pct_rank_3y": "REAL",
    "dy_3y_avg_pct": "REAL",
    "dy_spread_pct": "REAL",
    "earnings_yield_spread_pct": "REAL",
    "max_dd_1y_pct": "REAL",
    "vol_1y_pct": "REAL",
    "drawdown_52w_high_pct": "REAL",
    "rebound_52w_low_pct": "REAL",
}

ANNUAL_EXTRA_COLS: Dict[str, str] = {
    "operating_costs": "REAL",
    "operating_profit": "REAL",
    "sales_fee": "REAL",
    "manage_fee": "REAL",
    "rd_fee": "REAL",
    "interest_expense": "REAL",
    "accounts_receivable": "REAL",
    "current_assets": "REAL",
    "invest_cf": "REAL",
    "finance_cf": "REAL",
    "div_interest_cash": "REAL",
}

PRICE_EXTRA_COLS: Dict[str, str] = {
    "open_price": "REAL",
    "high_price": "REAL",
    "low_price": "REAL",
    "volume": "REAL",
    "amount": "REAL",
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS watchlist (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    sector TEXT,
    sub_sector TEXT,
    tier TEXT,
    business_moat TEXT,
    target_yield_buy_pct REAL,
    key_risk_to_watch TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS market_snapshots (
    code TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    name TEXT,
    price REAL,
    pe_ttm REAL,
    pb REAL,
    market_cap_billion REAL,
    dividend_yield_pct REAL,
    dps_ttm REAL,
    dividend_basis TEXT,
    roe_pct REAL,
    roe_avg_3y_pct REAL,
    profit_yoy_pct REAL,
    debt_ratio_pct REAL,
    payout_ratio_pct REAL,
    fcf_to_dividend REAL,
    consecutive_div_years INTEGER,
    list_date TEXT,
    data_source TEXT,
    mcap_basis TEXT,
    PRIMARY KEY (code, snapshot_date)
);

CREATE TABLE IF NOT EXISTS dividend_history (
    code TEXT NOT NULL,
    report_year TEXT NOT NULL,
    cash_div_per_share REAL,
    ex_dividend_date TEXT,
    payout_ratio_pct REAL,
    plan_desc TEXT,
    updated_at TEXT,
    PRIMARY KEY (code, report_year, ex_dividend_date)
);

CREATE TABLE IF NOT EXISTS portfolio_holdings (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    shares REAL NOT NULL DEFAULT 0,
    avg_cost REAL NOT NULL DEFAULT 0,
    first_buy_date TEXT,
    notes TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS dividend_cashflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    pay_date TEXT NOT NULL,
    shares_held REAL NOT NULL,
    div_per_share REAL NOT NULL,
    tax_rate REAL NOT NULL DEFAULT 0.0,
    net_cash_received REAL NOT NULL,
    reinvested_shares REAL DEFAULT 0,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS financial_annual_cache (
    code TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    operating_income REAL,
    parent_net_profit REAL,
    basic_eps REAL,
    ocf REAL,
    capex REAL,
    fcf REAL,
    cash_on_hand REAL,
    assets_total REAL,
    total_debt REAL,
    holder_equity REAL,
    official_wroe REAL,
    official_deduct_wroe REAL,
    official_debt_ratio REAL,
    updated_at TEXT,
    PRIMARY KEY (code, fiscal_year)
);

CREATE TABLE IF NOT EXISTS price_history_cache (
    code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    close_price REAL,
    adjust TEXT DEFAULT 'forward',
    PRIMARY KEY (code, trade_date, adjust)
);

CREATE TABLE IF NOT EXISTS index_membership (
    index_code TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    as_of_date TEXT,
    PRIMARY KEY (index_code, code)
);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS saved_views (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    config_json TEXT NOT NULL,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS stock_industry_map (
    code TEXT PRIMARY KEY,
    industry_name TEXT NOT NULL,
    index_thscode TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    trace_id TEXT PRIMARY KEY,
    mode TEXT,
    source_note TEXT,
    started_at TEXT,
    finished_at TEXT,
    status TEXT,
    total_codes INTEGER,
    updated_div_codes INTEGER,
    stale_div_codes INTEGER,
    stale_codes_json TEXT,
    errors_json TEXT,
    duration_sec REAL,
    summary_json TEXT
);

CREATE TABLE IF NOT EXISTS signal_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    event_date TEXT NOT NULL,
    event_type TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    price REAL,
    px_fwd REAL,
    dy_fy_pct REAL,
    dy_pct_rank_5y REAL,
    px_pct_rank_5y REAL,
    score REAL,
    score_quality TEXT,
    red_flags TEXT,
    details TEXT,
    created_at TEXT,
    UNIQUE(code, event_date, event_type, rule_version)
);

CREATE TABLE IF NOT EXISTS signal_outcomes (
    event_id INTEGER NOT NULL,
    horizon_days INTEGER NOT NULL,
    eval_status TEXT NOT NULL,
    unable_reason TEXT,
    eval_date TEXT,
    total_return_pct REAL,
    mae_pct REAL,
    next_fy_dps_change_pct REAL,
    evaluated_at TEXT,
    PRIMARY KEY (event_id, horizon_days)
);

CREATE TABLE IF NOT EXISTS alert_deliveries (
    dedup_key TEXT PRIMARY KEY,
    code TEXT,
    event_type TEXT,
    channel TEXT,
    sent_at TEXT,
    cooldown_until TEXT,
    status TEXT,
    summary TEXT
);

CREATE TABLE IF NOT EXISTS announcement_checks (
    code TEXT PRIMARY KEY,
    checked_date TEXT,
    source TEXT,
    status TEXT,
    items_json TEXT,
    summary_text TEXT,
    checked_at TEXT
);

CREATE TABLE IF NOT EXISTS stock_research_notes (
    code TEXT PRIMARY KEY,
    stance TEXT,
    thesis TEXT,
    falsification TEXT,
    catalysts TEXT,
    custom_target_yield REAL,
    updated_at TEXT
);
"""

BASE_SNAPSHOT_COLS = [
    "code", "name", "price", "pe_ttm", "pb", "market_cap_billion",
    "dividend_yield_pct", "dps_ttm", "dividend_basis", "roe_pct",
    "roe_avg_3y_pct", "profit_yoy_pct", "debt_ratio_pct", "payout_ratio_pct",
    "fcf_to_dividend", "consecutive_div_years", "list_date", "data_source", "mcap_basis",
]
SNAPSHOT_COLS = BASE_SNAPSHOT_COLS + [c for c in SNAPSHOT_EXTRA_COLS if c not in BASE_SNAPSHOT_COLS]


class DividendDB:
    """SQLite 本地红利数仓管理器。"""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA_SQL)
            existing = {r[1] for r in conn.execute("PRAGMA table_info(market_snapshots)").fetchall()}
            for col, col_type in SNAPSHOT_EXTRA_COLS.items():
                if col not in existing:
                    conn.execute(f"ALTER TABLE market_snapshots ADD COLUMN {col} {col_type}")
            ann_existing = {r[1] for r in conn.execute("PRAGMA table_info(financial_annual_cache)").fetchall()}
            for col, col_type in ANNUAL_EXTRA_COLS.items():
                if col not in ann_existing:
                    conn.execute(f"ALTER TABLE financial_annual_cache ADD COLUMN {col} {col_type}")
            px_existing = {r[1] for r in conn.execute("PRAGMA table_info(price_history_cache)").fetchall()}
            for col, col_type in PRICE_EXTRA_COLS.items():
                if col not in px_existing:
                    conn.execute(f"ALTER TABLE price_history_cache ADD COLUMN {col} {col_type}")

    def set_meta(self, key: str, value: str) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sql = (
            "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at"
        )
        with self._connect() as conn:
            conn.execute(sql, (key, str(value), now))

    def get_meta(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
            return str(row[0]) if row else default

    def upsert_watchlist(self, df: pd.DataFrame, replace_all: bool = False) -> int:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        records = []
        for _, row in df.iterrows():
            raw_t = row.get("target_yield_buy_pct")
            target_val = pd.to_numeric(raw_t, errors="coerce") if raw_t is not None and str(raw_t).strip() != "" else float("nan")
            records.append(
                (
                    str(row["code"]).zfill(6),
                    str(row["name"]),
                    str(row.get("sector", "")),
                    str(row.get("sub_sector", "")),
                    str(row.get("tier", "")),
                    str(row.get("business_moat", "")),
                    float(target_val) if pd.notna(target_val) else None,
                    str(row.get("key_risk_to_watch", "")),
                    now,
                )
            )
        sql = """
        INSERT INTO watchlist (
            code, name, sector, sub_sector, tier, business_moat,
            target_yield_buy_pct, key_risk_to_watch, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(code) DO UPDATE SET
            name=excluded.name, sector=excluded.sector, sub_sector=excluded.sub_sector,
            tier=excluded.tier, business_moat=excluded.business_moat,
            target_yield_buy_pct=excluded.target_yield_buy_pct,
            key_risk_to_watch=excluded.key_risk_to_watch, updated_at=excluded.updated_at
        """
        with self._connect() as conn:
            if replace_all:
                conn.execute("DELETE FROM watchlist")
            conn.executemany(sql, records)
        return len(records)

    def save_market_snapshots(self, df: pd.DataFrame, snapshot_date: Optional[str] = None) -> int:
        if df.empty:
            return 0
        snap_date = snapshot_date or datetime.now().strftime("%Y-%m-%d")
        insert_cols = ["code", "snapshot_date"] + SNAPSHOT_COLS[1:]
        placeholders = ", ".join(["?"] * len(insert_cols))
        updates = ", ".join(f"{c}=excluded.{c}" for c in SNAPSHOT_COLS[1:])
        sql = (
            f"INSERT INTO market_snapshots ({', '.join(insert_cols)}) "
            f"VALUES ({placeholders}) ON CONFLICT(code, snapshot_date) DO UPDATE SET {updates}"
        )
        rows = []
        for _, r in df.iterrows():
            vals = [str(r["code"]).zfill(6), str(r.get("trade_date") or snap_date)]
            for c in SNAPSHOT_COLS[1:]:
                v = r.get(c)
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    vals.append(None)
                elif isinstance(v, (bool,)):
                    vals.append(int(v))
                else:
                    vals.append(v)
            rows.append(tuple(vals))
        with self._connect() as conn:
            conn.executemany(sql, rows)
        return len(rows)

    def save_dividend_history(
        self, df: pd.DataFrame, replace_codes: Optional[List[str]] = None
    ) -> int:
        """写入分红历史并实施 last-good 保护：仅替换本次确实返回了有效记录的代码，抓取失败代码保留旧数据。"""
        if df.empty:
            return 0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sql = """
        INSERT INTO dividend_history (
            code, report_year, cash_div_per_share, ex_dividend_date,
            payout_ratio_pct, plan_desc, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(code, report_year, ex_dividend_date) DO UPDATE SET
            cash_div_per_share=excluded.cash_div_per_share,
            payout_ratio_pct=excluded.payout_ratio_pct,
            plan_desc=excluded.plan_desc, updated_at=excluded.updated_at
        """
        rows = [
            (
                str(r["code"]).zfill(6),
                str(r.get("report_year", "")),
                None if pd.isna(r.get("cash_div_per_share")) else float(r["cash_div_per_share"]),
                str(r.get("ex_dividend_date", "")),
                None if pd.isna(r.get("payout_ratio_pct")) else float(r["payout_ratio_pct"]),
                str(r.get("plan_desc", "")),
                now,
            )
            for _, r in df.iterrows()
        ]
        present_codes = {r[0] for r in rows}
        with self._connect() as conn:
            if replace_codes:
                safe_replace = sorted({str(c).zfill(6) for c in replace_codes} & present_codes)
                if safe_replace:
                    q = ",".join(["?"] * len(safe_replace))
                    conn.execute(f"DELETE FROM dividend_history WHERE code IN ({q})", safe_replace)
            conn.executemany(sql, rows)
        return len(rows)

    def read_snapshot_dates(self, limit: int = 30) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT snapshot_date FROM market_snapshots ORDER BY snapshot_date DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [str(r[0]) for r in rows]

    def read_snapshots_by_date(self, snapshot_date: str) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query(
                "SELECT * FROM market_snapshots WHERE snapshot_date = ?", conn, params=(str(snapshot_date),)
            )

    def read_stock_snapshot_history(self, code: str, limit: int = 60) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query(
                "SELECT * FROM market_snapshots WHERE code = ? ORDER BY snapshot_date DESC LIMIT ?",
                conn, params=(str(code).zfill(6), int(limit)),
            )

    def save_research_note(
        self, code: str, stance: str = "", thesis: str = "", falsification: str = "",
        catalysts: str = "", custom_target_yield: Optional[float] = None,
    ) -> Dict[str, object]:
        pure = str(code).zfill(6)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sql = """
        INSERT INTO stock_research_notes (code, stance, thesis, falsification, catalysts, custom_target_yield, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(code) DO UPDATE SET
            stance=excluded.stance, thesis=excluded.thesis, falsification=excluded.falsification,
            catalysts=excluded.catalysts, custom_target_yield=excluded.custom_target_yield, updated_at=excluded.updated_at
        """
        with self._connect() as conn:
            conn.execute(sql, (pure, stance.strip(), thesis.strip(), falsification.strip(), catalysts.strip(), custom_target_yield, now))
        return self.read_research_note(pure)

    def read_research_note(self, code: str) -> Dict[str, object]:
        pure = str(code).zfill(6)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT code, stance, thesis, falsification, catalysts, custom_target_yield, updated_at "
                "FROM stock_research_notes WHERE code = ?",
                (pure,),
            ).fetchone()
        if not row:
            return {"code": pure, "stance": "", "thesis": "", "falsification": "", "catalysts": "", "custom_target_yield": None, "updated_at": ""}
        return {
            "code": row[0], "stance": row[1] or "", "thesis": row[2] or "",
            "falsification": row[3] or "", "catalysts": row[4] or "",
            "custom_target_yield": row[5], "updated_at": row[6] or "",
        }

    def table_row_counts(self) -> Dict[str, int]:
        tables = (
            "watchlist", "market_snapshots", "dividend_history", "financial_annual_cache",
            "price_history_cache", "index_membership", "pipeline_runs", "signal_events",
            "signal_outcomes", "alert_deliveries", "announcement_checks",
        )
        out: Dict[str, int] = {}
        with self._connect() as conn:
            for t in tables:
                try:
                    out[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
                except sqlite3.Error:
                    out[t] = -1
        return out

    def read_watchlist(self) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query("SELECT * FROM watchlist ORDER BY tier, sector, code", conn)

    def read_latest_snapshots(self) -> pd.DataFrame:
        sql = """
        SELECT m.* FROM market_snapshots m
        INNER JOIN (SELECT code, MAX(snapshot_date) AS max_date FROM market_snapshots GROUP BY code) latest
        ON m.code = latest.code AND m.snapshot_date = latest.max_date
        """
        with self._connect() as conn:
            return pd.read_sql_query(sql, conn)

    def read_dividend_history(self, code: Optional[str] = None) -> pd.DataFrame:
        with self._connect() as conn:
            if code:
                return pd.read_sql_query(
                    "SELECT * FROM dividend_history WHERE code = ? ORDER BY ex_dividend_date DESC, report_year DESC",
                    conn,
                    params=(str(code).zfill(6),),
                )
            return pd.read_sql_query("SELECT * FROM dividend_history ORDER BY code, ex_dividend_date DESC", conn)

    def upsert_portfolio_from_df(self, df: pd.DataFrame) -> int:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sql = """
        INSERT INTO portfolio_holdings (code, name, shares, avg_cost, first_buy_date, notes, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(code) DO UPDATE SET
            name=excluded.name, shares=excluded.shares, avg_cost=excluded.avg_cost,
            first_buy_date=excluded.first_buy_date, notes=excluded.notes, updated_at=excluded.updated_at
        """
        rows = [
            (
                str(r["code"]).zfill(6), str(r["name"]), float(r["shares"]), float(r["avg_cost"]),
                str(r.get("first_buy_date", "")), str(r.get("notes", "")), now,
            )
            for _, r in df.iterrows()
        ]
        with self._connect() as conn:
            conn.executemany(sql, rows)
        return len(rows)

    def delete_holding(self, code: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM portfolio_holdings WHERE code = ?", (str(code).zfill(6),))

    def clear_portfolio(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM portfolio_holdings")

    def read_portfolio(self) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query("SELECT * FROM portfolio_holdings ORDER BY code", conn)

    def add_dividend_cashflow(
        self, code: str, name: str, pay_date: str, shares_held: float, div_per_share: float,
        tax_rate: float = 0.0, reinvested_shares: float = 0.0, notes: str = "",
    ) -> int:
        net_cash = round(float(shares_held) * float(div_per_share) * (1.0 - float(tax_rate)), 2)
        sql = (
            "INSERT INTO dividend_cashflows (code, name, pay_date, shares_held, div_per_share, "
            "tax_rate, net_cash_received, reinvested_shares, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        with self._connect() as conn:
            cur = conn.execute(sql, (str(code).zfill(6), str(name), str(pay_date), float(shares_held),
                                     float(div_per_share), float(tax_rate), net_cash, float(reinvested_shares), str(notes)))
            return int(cur.lastrowid)

    def read_dividend_cashflows(self, code: Optional[str] = None) -> pd.DataFrame:
        with self._connect() as conn:
            if code:
                return pd.read_sql_query(
                    "SELECT * FROM dividend_cashflows WHERE code = ? ORDER BY pay_date DESC, id DESC",
                    conn, params=(str(code).zfill(6),),
                )
            return pd.read_sql_query("SELECT * FROM dividend_cashflows ORDER BY pay_date DESC, id DESC", conn)

    def delete_dividend_cashflow(self, record_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM dividend_cashflows WHERE id = ?", (int(record_id),))

    def save_view(self, name: str, config_json: str) -> int:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sql = (
            "INSERT INTO saved_views (name, config_json, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET config_json=excluded.config_json, created_at=excluded.created_at"
        )
        with self._connect() as conn:
            cur = conn.execute(sql, (name.strip(), config_json, now))
            return int(cur.lastrowid)

    def read_saved_views(self) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, name, config_json, created_at FROM saved_views ORDER BY id DESC").fetchall()
            return [{"id": r[0], "name": r[1], "config_json": r[2], "created_at": r[3]} for r in rows]

    def delete_view(self, view_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM saved_views WHERE id = ?", (int(view_id),))
