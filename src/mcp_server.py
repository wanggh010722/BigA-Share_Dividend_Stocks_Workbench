"""红利研究院 - 零依赖只读 MCP Server（JSON-RPC 2.0 over stdio）。

启动方式：
    python -m src.mcp_server

安全边界：
- 所有日志重定向到 stderr，stdout 仅输出 JSON-RPC 协议消息；
- 严格只读：不提供写配置、触发刷新或发送推送等工具；
- 绝不读取或回显 .env.local、API Key、Webhook URL。
"""
from __future__ import annotations

import json
import logging
import math
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd

from src.announcements import read_cached_announcement_check
from src.config_loader import load_screening_rules
from src.database import DividendDB
from src.db_cache import read_financial_annual
from src.dividend_metrics import strip_code
from src.history_diff import read_stock_timeline
from src.pool_loader import load_unified_scored_pool
from src.screener import RULE_VERSION, DividendScreener

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "dividend-research-workbench", "version": "4.0.0"}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "query_dividend_pool",
        "description": "按条件筛选红利研究院合并池（精选池 ∪ 中证红利 ∪ 红利低波），返回确定性指标与数据质量标签。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sector": {"type": "string", "description": "一级赛道精确筛选，例如 银行 / 公用事业 / 煤炭能源"},
                "tier": {"type": "string", "description": "梯队前缀，例如 T1 / T2 / T3 / 指数纳入"},
                "signal": {"type": "string", "description": "操作信号关键字，例如 击球区 / 观察 / 预警 / 回调"},
                "min_dividend_yield": {"type": "number", "description": "最低归属财年股息率(%)"},
                "max_px_rank_5y": {"type": "number", "description": "最高股价近5年分位(%)"},
                "only_no_flag": {"type": "boolean", "description": "仅保留无硬红旗标的"},
                "only_hard_filter_pass": {"type": "boolean", "description": "仅保留三态硬筛选全部通过的标的"},
                "only_csi_div": {"type": "boolean", "description": "仅中证红利(000922)成分股"},
                "only_low_vol": {"type": "boolean", "description": "仅红利低波(H30269)成分股"},
                "sort_by": {"type": "string", "description": "排序字段，默认 score，可选 dy_fy_pct / dy_pct_rank_5y / px_pct_rank_5y / official_roe_pct"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "返回条数上限，默认 20"},
            },
        },
    },
    {
        "name": "get_stock_dividend_profile",
        "description": "查询单只 A 股的完整红利研究档案（双分位、拓展指标、五维分与数据质量、近4年财报、分红历史与公告缓存）。",
        "inputSchema": {
            "type": "object",
            "properties": {"code": {"type": "string", "description": "6位股票代码，如 600900 或 600900.SH"}},
            "required": ["code"],
        },
    },
    {
        "name": "list_red_flag_warnings",
        "description": "列出红利池中的硬红旗预警、派息频次变动与观察提示清单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["hard", "freq", "watch"], "description": "清单类型：hard=硬红旗, freq=派息频次变动, watch=观察提示"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "name": "check_dividend_rules",
        "description": "对单只股票执行三态（pass/fail/missing）准入与硬筛选逐项核查，展示当前值、阈值与目标买点差距。",
        "inputSchema": {
            "type": "object",
            "properties": {"code": {"type": "string", "description": "6位股票代码，如 600900"}},
            "required": ["code"],
        },
    },
]


def _clean(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean(x) for x in obj]
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else round(obj, 4)
    try:
        if pd.isna(obj):
            return None
    except Exception:
        pass
    if hasattr(obj, "item"):
        try:
            return _clean(obj.item())
        except Exception:
            pass
    return obj


def _load_pool_and_rules():
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()
    rf_saved = db.get_meta("cn_10y_bond_yield_pct")
    if rf_saved:
        rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
        rules["benchmark"]["cn_10y_bond_yield_date"] = db.get_meta("cn_10y_bond_yield_date", "配置值")
    scored, stats = load_unified_scored_pool(db, rules)
    return db, rules, scored, stats


def handle_tool_call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    db, rules, scored, stats = _load_pool_and_rules()
    if name == "query_dividend_pool":
        df = scored.copy()
        if args.get("sector"):
            df = df[df["sector"] == str(args["sector"])]
        if args.get("tier"):
            df = df[df["tier"].astype(str).str.startswith(str(args["tier"]))]
        if args.get("signal"):
            df = df[df["action_signal"].astype(str).str.contains(str(args["signal"]), na=False)]
        if args.get("min_dividend_yield") is not None:
            df = df[pd.to_numeric(df["dy_fy_pct"], errors="coerce") >= float(args["min_dividend_yield"])]
        if args.get("max_px_rank_5y") is not None:
            df = df[pd.to_numeric(df["px_pct_rank_5y"], errors="coerce") <= float(args["max_px_rank_5y"])]
        if args.get("only_no_flag"):
            df = df[df["red_flag_count"].fillna(0) == 0]
        if args.get("only_hard_filter_pass"):
            df = df[df["hard_filter_pass"].eq(True)]
        if args.get("only_csi_div"):
            df = df[df["in_csi_div"] == 1]
        if args.get("only_low_vol"):
            df = df[df["in_low_vol"] == 1]
        sort_by = str(args.get("sort_by") or "score")
        if sort_by not in df.columns:
            sort_by = "score"
        asc = sort_by in ("px_pct_rank_5y", "pe_ttm", "vol_1y_pct")
        df = df.sort_values(by=sort_by, ascending=asc, na_position="last").head(max(1, min(int(args.get("limit", 20)), 100)))
        cols = [
            "code", "name", "tier", "sector", "trade_date", "price", "dy_fy_pct", "dy_3y_avg_pct",
            "dy_spread_pct", "px_pct_rank_5y", "dy_pct_rank_5y", "official_roe_pct", "score",
            "score_coverage", "score_quality", "action_signal", "red_flag_count", "red_flags", "hard_filter_pass",
        ]
        use_cols = [c for c in cols if c in df.columns]
        return _clean({"pool_stats": stats, "rule_version": RULE_VERSION, "matched": int(len(df)), "items": df[use_cols].to_dict(orient="records")})

    if name == "get_stock_dividend_profile":
        code = strip_code(str(args.get("code") or ""))
        sub = scored[scored["code"] == code]
        if sub.empty:
            return {"error": f"合并池中未找到股票 {code}"}
        row = sub.iloc[0].to_dict()
        row.pop("filter_checks_json", None)
        ann = read_financial_annual(db, code).sort_values("fiscal_year").tail(4)
        divs = db.read_dividend_history(code).head(25)
        timeline = read_stock_timeline(db, code, limit=10)
        notice = read_cached_announcement_check(db, code)
        return _clean({
            "stock": row,
            "annual_financials": ann.to_dict(orient="records"),
            "recent_dividends": divs.to_dict(orient="records"),
            "timeline": timeline,
            "announcement_check": notice,
        })

    if name == "list_red_flag_warnings":
        kind = str(args.get("kind") or "hard")
        lim = max(1, min(int(args.get("limit", 30)), 100))
        if kind == "freq":
            df = scored[~scored.get("div_freq_shift", pd.Series("", index=scored.index)).astype(str).str.contains("稳定")]
        elif kind == "watch":
            df = scored[(scored["red_flag_count"] == 0) & (scored["watch_notes"] != "-")]
        else:
            df = scored[scored["red_flag_count"] > 0]
        cols = ["code", "name", "sector", "dy_fy_pct", "dy_365d_pct", "official_roe_pct", "score", "score_quality", "red_flags", "watch_notes", "div_freq_shift"]
        return _clean({"kind": kind, "total": int(len(df)), "items": df[[c for c in cols if c in df.columns]].head(lim).to_dict(orient="records")})

    if name == "check_dividend_rules":
        code = strip_code(str(args.get("code") or ""))
        sub = scored[scored["code"] == code]
        if sub.empty:
            return {"error": f"合并池中未找到股票 {code}"}
        r = sub.iloc[0]
        sc = DividendScreener(rules)
        u_ok, u_items, _ = sc.check_universe_detail(r)
        h_ok, h_items, _ = sc.check_hard_filters_detail(r)
        target_buy, t_src = sc.resolve_target_yield(r)
        dy = r.get("dy_fy_pct")
        gap = round(float(dy) - float(target_buy), 2) if (dy is not None and pd.notna(dy) and target_buy is not None) else None
        return _clean({
            "code": code, "name": r.get("name"), "rule_version": RULE_VERSION,
            "universe_pass": u_ok, "hard_filter_pass": h_ok,
            "effective_target_yield_pct": target_buy, "target_source": t_src,
            "current_dy_fy_pct": dy, "spread_to_buy_target_pct": gap,
            "score": r.get("score"), "score_coverage": r.get("score_coverage"), "score_missing_dims": r.get("score_missing_dims"),
            "checks": u_items + h_items,
        })

    raise ValueError(f"未知只读工具: {name}")


def _send(msg: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        method = req.get("method")
        req_id = req.get("id")
        if method == "notifications/initialized":
            continue
        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}})
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = req.get("params") or {}
            tname = params.get("name", "")
            targs = params.get("arguments") or {}
            try:
                out = handle_tool_call(tname, targs)
                is_err = isinstance(out, dict) and bool(out.get("error"))
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "isError": is_err}})
            except Exception as exc:
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}], "isError": True}})
        elif req_id is not None:
            _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})


if __name__ == "__main__":
    main()
