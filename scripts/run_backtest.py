"""运行近 4 年含息前复权历史回测并保存净值与统计表。"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.backtest import run_watchlist_backtest
from src.config_loader import PROCESSED_DATA_DIR, load_screening_rules
from src.database import DividendDB
from src.fuyao_client import FuyaoClient
from src.screener import DividendScreener

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()
    rf_saved = db.get_meta("cn_10y_bond_yield_pct")
    if rf_saved:
        rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
    wl = db.read_watchlist()
    sn = db.read_latest_snapshots()
    merged = wl.merge(sn.drop(columns=["name"], errors="ignore"), on="code", how="left")
    scored = DividendScreener(rules).score_dataframe(merged)

    rf_annual = float(rules.get("benchmark", {}).get("cn_10y_bond_yield_pct", 1.5497)) / 100.0
    nav_df, summary_df = run_watchlist_backtest(db, FuyaoClient(), scored, years=4, rf_annual=rf_annual)

    PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    nav_path = PROCESSED_DATA_DIR / "backtest_nav.csv"
    sum_path = PROCESSED_DATA_DIR / "backtest_summary.csv"
    nav_df.to_csv(nav_path, index=False, encoding="utf-8-sig")
    summary_df.to_csv(sum_path, index=False, encoding="utf-8-sig")
    logger.info("回测完成！结果已保存:\n%s", summary_df.to_string(index=False))


if __name__ == "__main__":
    main()
