"""基于同花顺扶摇官方行业目录（8811xx.TI）构建并缓存个股真实行业映射。"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, Iterable, List

from src.database import DividendDB
from src.dividend_metrics import strip_code
from src.fuyao_client import FuyaoClient, FuyaoDailyLimitError

logger = logging.getLogger(__name__)


def read_industry_map(db: DividendDB) -> Dict[str, str]:
    with db._connect() as conn:
        rows = conn.execute("SELECT code, industry_name FROM stock_industry_map").fetchall()
        return {str(r[0]).zfill(6): str(r[1]) for r in rows}


def sync_ths_industry_map(client: FuyaoClient, db: DividendDB, target_codes: Iterable[str]) -> Dict[str, str]:
    """仅当存在未映射的目标股票时，扫描同花顺标准行业（8811*.TI）成分股并永久缓存。"""
    current = read_industry_map(db)
    targets = {strip_code(c) for c in target_codes}
    missing = targets - set(current.keys())
    if not missing:
        return current

    try:
        catalog = client.get_data("/api/a-share-index/catalog/ths-index-list", {"tag": "industry"}).get("item") or []
    except Exception as exc:
        logger.warning("获取同花顺行业目录失败: %s", exc)
        return current

    # 8811xx.TI / 8812xx.TI 为同花顺标准二级行业（含农化制品、工程机械、多元金融等）
    std_inds = [it for it in catalog if str(it.get("thscode", "")).startswith(("8811", "8812"))]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    to_save: List[tuple] = []

    for ind in std_inds:
        if not missing:
            break
        thsc = str(ind.get("thscode", ""))
        ind_name = str(ind.get("name", "")).strip()
        if not thsc or not ind_name:
            continue
        try:
            items = client.fetch_index_constituents(thsc)
        except FuyaoDailyLimitError as exc:
            logger.warning("行业成分扫描触发日限额，停止继续扫描: %s", exc)
            break
        except Exception:
            continue
        for it in items:
            code = strip_code(it.get("ticker", ""))
            if not code:
                continue
            if code not in current:
                current[code] = ind_name
                to_save.append((code, ind_name, thsc, now))
                missing.discard(code)

    if to_save:
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO stock_industry_map (code, industry_name, index_thscode, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(code) DO UPDATE SET industry_name=excluded.industry_name, index_thscode=excluded.index_thscode, updated_at=excluded.updated_at",
                to_save,
            )
            conn.commit()
        logger.info("已新增缓存同花顺行业映射 %d 条（剩余未映射 %d 只）", len(to_save), len(missing))
    return current
