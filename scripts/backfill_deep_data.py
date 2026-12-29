"""专项补全 132 只合并池的完整三表科目与近 5 年前复权/不复权 OHLCV（幂等，跳过已完整标的）。"""
from __future__ import annotations

import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd

from src.config_loader import load_screening_rules
from src.database import DividendDB
from src.db_cache import upsert_financial_annual, upsert_price_history
from src.dividend_metrics import strip_code, to_thscode
from src.fuyao_client import FuyaoClient
from src.pool_loader import load_unified_scored_pool
from src.trading_calendar import last_completed_trade_date

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def _to_float(v: Any) -> Optional[float]:
    try:
        return None if v is None or pd.isna(v) else float(v)
    except (TypeError, ValueError):
        return None


def backfill_three_statements(db: DividendDB, codes: List[str]) -> int:
    with db._connect() as conn:
        done = {
            r[0] for r in conn.execute(
                "SELECT code FROM financial_annual_cache WHERE operating_profit IS NOT NULL GROUP BY code HAVING COUNT(*) >= 3"
            ).fetchall()
        }
    todo = [c for c in codes if c not in done]
    if not todo:
        logger.info("三表扩展科目已完整，无需补拉。")
        return 0
    logger.info("开始补拉 %d 只标的近 4 年完整三大报表（扶摇批量接口）...", len(todo))
    cli = FuyaoClient()
    thscodes = [to_thscode(c) for c in todo]
    inc = cli.fetch_financial_batch("income-statements", thscodes, period="annual", limit=4)
    bs = cli.fetch_financial_batch("balance-sheets", thscodes, period="annual", limit=4)
    cf = cli.fetch_financial_batch("cash-flow-statements", thscodes, period="annual", limit=4)

    rows: List[Dict[str, Any]] = []
    for code, thsc in zip(todo, thscodes):
        bs_map = {int(r["fiscal_year"]): r for r in bs.get(thsc, []) if r.get("fiscal_year")}
        cf_map = {int(r["fiscal_year"]): r for r in cf.get(thsc, []) if r.get("fiscal_year")}
        for r in inc.get(thsc, []):
            yr = r.get("fiscal_year")
            if not yr:
                continue
            yr_i = int(yr)
            bs_r, cf_r = bs_map.get(yr_i, {}), cf_map.get(yr_i, {})
            ocf = _to_float(cf_r.get("act_cash_flow_net"))
            capex = abs(_to_float(cf_r.get("pay_fixed_assets_etc_cash")) or 0.0) if ocf is not None else None
            fcf = (ocf - capex) if (ocf is not None and capex is not None) else None
            rows.append({
                "code": code, "fiscal_year": yr_i,
                "operating_income": _to_float(r.get("operating_income")),
                "operating_costs": _to_float(r.get("operating_costs")),
                "operating_profit": _to_float(r.get("operating_profit")),
                "sales_fee": _to_float(r.get("sales_fee")),
                "manage_fee": _to_float(r.get("manage_fee")),
                "rd_fee": _to_float(r.get("research_and_development_expenses")),
                "interest_expense": _to_float(r.get("interest_expenses")),
                "parent_net_profit": _to_float(r.get("parent_holder_net_profit")),
                "basic_eps": _to_float(r.get("basic_eps")),
                "ocf": ocf, "capex": capex, "fcf": fcf,
                "invest_cf": _to_float(cf_r.get("invest_cash_flow_net")),
                "finance_cf": _to_float(cf_r.get("financing_cash_flow_net")),
                "div_interest_cash": _to_float(cf_r.get("pay_dividends_profits_interest_cash")),
                "cash_on_hand": _to_float(bs_r.get("cash")),
                "accounts_receivable": _to_float(bs_r.get("accounts_receivable")),
                "current_assets": _to_float(bs_r.get("total_current_assets")),
                "assets_total": _to_float(bs_r.get("assets_total")),
                "total_debt": _to_float(bs_r.get("total_debt")),
                "holder_equity": _to_float(bs_r.get("holder_equity_total")),
            })
    n = upsert_financial_annual(db, rows)
    logger.info("三表扩展科目写入完成: %d 行", n)
    return n


def _fetch_sina_one(code: str, start_s: str, end_s: str, adjust: str) -> Tuple[str, str, List[Dict[str, Any]]]:
    import akshare as ak  # type: ignore

    prefix = "sh" if code.startswith(("60", "68", "90")) else ("bj" if code.startswith(("43", "83", "87", "92")) else "sz")
    s_adj = "qfq" if adjust == "forward" else ""
    for attempt in range(3):
        try:
            df = ak.stock_zh_a_daily(symbol=f"{prefix}{code}", start_date=start_s, end_date=end_s, adjust=s_adj)
            if df is None or df.empty:
                return code, adjust, []
            out = [
                {
                    "code": code,
                    "trade_date": str(r["date"])[:10],
                    "open_price": float(r["open"]) if pd.notna(r.get("open")) else None,
                    "high_price": float(r["high"]) if pd.notna(r.get("high")) else None,
                    "low_price": float(r["low"]) if pd.notna(r.get("low")) else None,
                    "close_price": float(r["close"]),
                    "volume": float(r["volume"]) if pd.notna(r.get("volume")) else None,
                    "amount": float(r["amount"]) if pd.notna(r.get("amount")) else None,
                }
                for _, r in df.iterrows()
                if pd.notna(r.get("close")) and float(r["close"]) > 0
            ]
            return code, adjust, out
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return code, adjust, []


def backfill_ohlcv(db: DividendDB, codes: List[str], years: int = 5, workers: int = 4) -> int:
    end_dt = last_completed_trade_date()
    start_dt = end_dt - timedelta(days=int(years * 365.25))
    start_s, end_s = start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d")

    tasks: List[Tuple[str, str]] = []
    with db._connect() as conn:
        for adj in ("forward", "none"):
            done = {
                r[0] for r in conn.execute(
                    "SELECT code FROM price_history_cache WHERE adjust = ? AND open_price IS NOT NULL GROUP BY code HAVING COUNT(*) >= 100",
                    (adj,),
                ).fetchall()
            }
            for c in codes:
                if c not in done:
                    tasks.append((c, adj))

    if not tasks:
        logger.info("前复权/不复权 OHLCV 均已完整，无需补拉。")
        return 0

    logger.info("开始补齐 %d 个 OHLCV 序列（%s ~ %s，并发=%d）...", len(tasks), start_s, end_s, workers)
    total_rows = 0
    buf: Dict[str, List[Dict[str, Any]]] = {"forward": [], "none": []}
    done_cnt = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_fetch_sina_one, c, start_s, end_s, adj) for c, adj in tasks]
        for fut in as_completed(futs):
            _, adj, rows = fut.result()
            done_cnt += 1
            if rows:
                buf[adj].extend(rows)
            if done_cnt % 20 == 0 or done_cnt == len(tasks):
                for a in ("forward", "none"):
                    if buf[a]:
                        total_rows += upsert_price_history(db, buf[a], adjust=a)
                        buf[a].clear()
                logger.info("OHLCV 补齐进度: %d/%d（累计写入 %d 行）", done_cnt, len(tasks), total_rows)
    return total_rows


def main() -> None:
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()
    scored, _ = load_unified_scored_pool(db, rules)
    codes = [strip_code(c) for c in scored["code"].tolist()]
    logger.info("合并池共 %d 只标的。", len(codes))
    backfill_three_statements(db, codes)
    backfill_ohlcv(db, codes, years=5, workers=4)
    logger.info("全量三表科目与 OHLCV 补齐结束。")


if __name__ == "__main__":
    main()
