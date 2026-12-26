from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
DB_PATH = DATA_DIR / "dividend_workbench.db"


def load_screening_rules(path: Path | None = None) -> Dict[str, Any]:
    """加载五维打分与排雷规则 YAML 配置。"""
    target = path or (CONFIG_DIR / "screening_rules.yaml")
    with open(target, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_core_watchlist(path: Path | None = None) -> pd.DataFrame:
    """加载核心攒股收息标的池 CSV，确保 6 位股票代码以字符串保存。"""
    target = path or (CONFIG_DIR / "core_watchlist.csv")
    df = pd.read_csv(target, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    return df
