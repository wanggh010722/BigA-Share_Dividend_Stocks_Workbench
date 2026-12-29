"""严格隔离的公告排雷副驾驶：按需拉取近 90 天公告并做确定性风险关键词核查。

红线约定：
- 不修改任何财务数值、硬筛选结果或五维总分；
- 严格区分 available / no_results / unavailable 三态；零命中不代表已排除风险。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Tuple

from src.database import DividendDB
from src.dividend_metrics import strip_code

logger = logging.getLogger(__name__)

RISK_KEYWORDS: Tuple[Tuple[str, str], ...] = (
    ("减持", "股东减持风险"),
    ("处罚", "监管处罚"),
    ("立案", "立案调查"),
    ("问询", "交易所问询"),
    ("警示函", "监管警示"),
    ("诉讼", "重大诉讼"),
    ("仲裁", "重大仲裁"),
    ("亏损", "业绩亏损提示"),
    ("下修", "业绩/预期下修"),
    ("终止分红", "分红终止"),
    ("取消分红", "分红取消"),
    ("不分配", "不分配利润"),
    ("资本开支", "大额资本开支"),
    ("增发", "再融资摊薄"),
    ("定增", "再融资摊薄"),
    ("配股", "再融资摊薄"),
    ("可转债", "潜在摊薄"),
    ("停牌", "停牌事件"),
)

POSITIVE_KEYWORDS: Tuple[Tuple[str, str], ...] = (
    ("回购", "股份回购"),
    ("增持", "股东增持"),
    ("中期分红", "中期分红"),
    ("分红回报规划", "分红规划承诺"),
    ("权益分派实施", "派息实施落地"),
)


def classify_notice_title(title: str) -> Tuple[str, List[str]]:
    text = str(title or "")
    risks = [lbl for kw, lbl in RISK_KEYWORDS if kw in text]
    if risks:
        return "risk", list(dict.fromkeys(risks))
    pos = [lbl for kw, lbl in POSITIVE_KEYWORDS if kw in text]
    if pos:
        return "dividend_or_positive", list(dict.fromkeys(pos))
    return "neutral", []


def read_cached_announcement_check(db: DividendDB, code: str) -> Dict[str, Any]:
    pure = strip_code(code)
    with db._connect() as conn:
        row = conn.execute(
            "SELECT code, checked_date, source, status, items_json, summary_text, checked_at "
            "FROM announcement_checks WHERE code = ?",
            (pure,),
        ).fetchone()
    if not row:
        return {
            "code": pure, "status": "not_checked", "provenance": "observed",
            "items": [], "summary_text": "尚未执行公告排雷检查（点击按钮按需拉取近90天公告）。",
            "checked_at": "",
        }
    return {
        "code": row[0], "checked_date": row[1], "source": row[2], "status": row[3],
        "provenance": "observed", "items": json.loads(row[4] or "[]"),
        "summary_text": row[5], "checked_at": row[6],
    }


def _save_check(db: DividendDB, code: str, source: str, status: str, items: List[Dict[str, Any]], summary: str) -> Dict[str, Any]:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_s = date.today().isoformat()
    with db._connect() as conn:
        conn.execute(
            "INSERT INTO announcement_checks (code, checked_date, source, status, items_json, summary_text, checked_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(code) DO UPDATE SET checked_date=excluded.checked_date, source=excluded.source, "
            "status=excluded.status, items_json=excluded.items_json, summary_text=excluded.summary_text, checked_at=excluded.checked_at",
            (code, today_s, source, status, json.dumps(items, ensure_ascii=False), summary, now),
        )
    return {
        "code": code, "checked_date": today_s, "source": source, "status": status,
        "provenance": "observed", "items": items, "summary_text": summary, "checked_at": now,
    }


def run_announcement_check(db: DividendDB, code: str, days: int = 90) -> Dict[str, Any]:
    """按需拉取单只股票近 N 天东财公告（AkShare），按红利风险关键词分类并落库。"""
    pure = strip_code(code)
    cutoff = date.today() - timedelta(days=int(days))
    try:
        import akshare as ak  # type: ignore

        raw = ak.stock_notice_report(symbol="全部", date=date.today().strftime("%Y%m%d"))
        # 优先尝试个股公告接口（若版本支持），避免拉全市场大表
        if hasattr(ak, "stock_zh_a_disclosure_report_cninfo"):
            df_c = ak.stock_zh_a_disclosure_report_cninfo(
                symbol=pure, market="沪深京", category="",
                start_date=cutoff.strftime("%Y%m%d"), end_date=date.today().strftime("%Y%m%d"),
            )
            if df_c is not None and not df_c.empty:
                return _parse_cninfo(db, pure, df_c, cutoff)
        if raw is None or raw.empty:
            return _save_check(db, pure, "akshare_notice", "no_results", [], f"已检索近{days}天公告，未返回记录（零命中不代表已排除风险）。")
        code_col = next((c for c in raw.columns if "代码" in c), "")
        title_col = next((c for c in raw.columns if "标题" in c or "公告名称" in c), "")
        date_col = next((c for c in raw.columns if "日期" in c), "")
        if not code_col or not title_col:
            return _save_check(db, pure, "akshare_notice", "unavailable", [], "公告接口字段结构变动，未能解析（请稍后重试）。")
        sub = raw[raw[code_col].astype(str).str.zfill(6) == pure].head(30)
        items = []
        for _, r in sub.iterrows():
            title = str(r.get(title_col) or "").strip()
            pub = str(r.get(date_col) or "")[:10] if date_col else ""
            url = str(r.get("网址") or r.get("链接") or "").strip()
            cat, tags = classify_notice_title(title)
            items.append({"title": title, "published_date": pub, "source": "eastmoney_notice", "url": url, "category": cat, "tags": tags})
        return _finalize(db, pure, "eastmoney_notice", items, days)
    except Exception as exc:
        logger.warning("公告排雷拉取失败 %s: %s", pure, str(exc)[:120])
        return _save_check(db, pure, "akshare_notice", "unavailable", [], f"本次公告抓取失败（{type(exc).__name__}），未排除公告面风险，不影响财务评分。")


def _parse_cninfo(db: DividendDB, pure: str, df_c: Any, cutoff: date) -> Dict[str, Any]:
    items = []
    for _, r in df_c.head(40).iterrows():
        title = str(r.get("公告标题") or "").strip()
        pub = str(r.get("公告时间") or "")[:10]
        if pub and pub < cutoff.isoformat():
            continue
        url = str(r.get("公告链接") or "").strip()
        cat, tags = classify_notice_title(title)
        items.append({"title": title, "published_date": pub, "source": "cninfo", "url": url, "category": cat, "tags": tags})
    return _finalize(db, pure, "cninfo", items, (date.today() - cutoff).days)


def _finalize(db: DividendDB, pure: str, source: str, items: List[Dict[str, Any]], days: int) -> Dict[str, Any]:
    if not items:
        return _save_check(db, pure, source, "no_results", [], f"已检索近{days}天公告，零命中（未发现命中不代表已排除风险）。")
    risk_cnt = sum(1 for it in items if it["category"] == "risk")
    pos_cnt = sum(1 for it in items if it["category"] == "dividend_or_positive")
    summary = f"近{days}天共检索 {len(items)} 条公告：命中风险提示 {risk_cnt} 条，分红/回购/增持类 {pos_cnt} 条（仅基于标题关键词确定性分类，不修改五维总分）。"
    return _save_check(db, pure, source, "available", items, summary)
