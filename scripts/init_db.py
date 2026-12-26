"""初始化 SQLite 本地数仓，并导入核心红利标的池与示例持仓模板。"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd

from src.config_loader import DATA_DIR, load_core_watchlist
from src.database import DividendDB


def main() -> None:
    db = DividendDB()
    db.init_schema()

    watchlist = load_core_watchlist()
    n_watch = db.upsert_watchlist(watchlist)
    print(f"[OK] 数据库初始化完成: {db.db_path}")
    print(f"[OK] 已导入/更新核心红利标的池: {n_watch} 只")

    portfolio_tpl = DATA_DIR / "portfolio_template.csv"
    if portfolio_tpl.exists() and db.read_portfolio().empty:
        pf_df = pd.read_csv(portfolio_tpl, dtype={"code": str})
        n_pf = db.upsert_portfolio_from_df(pf_df)
        print(f"[OK] 已初始化示例持仓台账: {n_pf} 条（可在 Web 工作台或模板中替换为个人真实持仓）")


if __name__ == "__main__":
    main()
