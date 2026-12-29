"""V4 全量升级回归测试：三态缺失、last-good、端点熔断、交易日历、异动冻结、后验门槛、公告、告警、MCP 与 HTTP 安全。"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from datetime import date, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import openpyxl
import pandas as pd
import pytest

from server.app import DividendHandler, invalidate_cache
from src.announcements import classify_notice_title, read_cached_announcement_check
from src.config_loader import load_screening_rules
from src.database import DividendDB
from src.db_cache import upsert_price_history
from src.diagnostics import build_data_overview, save_pipeline_run
from src.fuyao_client import EndpointCooldown, FuyaoAPIError, FuyaoClient
from src.history_diff import compute_snapshot_diff, persist_signal_events
from src.mcp_server import handle_tool_call
from src.notifier import dispatch_edge_alerts
from src.report_exporter import export_workbench_excel
from src.screener import RULE_VERSION, DividendScreener
from src.trading_calendar import find_interior_gaps, is_trading_day, last_completed_trade_date, market_phase


def test_tristate_filters_and_no_fake_50_score() -> None:
    sc = DividendScreener(load_screening_rules())
    df = pd.DataFrame([
        {
            "code": "600001", "name": "全缺测试股", "sector": "公用事业",
            "dy_fy_pct": np.nan, "dividend_yield_pct": np.nan,
            "pe_ttm": np.nan, "payout_ratio_pct": np.nan, "roe_pct": np.nan,
            "consecutive_div_years": np.nan, "market_cap_billion": np.nan, "list_date": "",
        },
        {
            "code": "600002", "name": "仅股息测试股", "sector": "公用事业",
            "dy_fy_pct": 5.5, "dividend_yield_pct": 5.5,
            "pe_ttm": np.nan, "payout_ratio_pct": np.nan, "roe_pct": np.nan,
            "consecutive_div_years": np.nan, "market_cap_billion": 200.0, "list_date": "2010-01-01",
        },
    ])
    res = sc.score_dataframe(df)
    r_miss = res[res["code"] == "600001"].iloc[0]
    r_part = res[res["code"] == "600002"].iloc[0]
    assert r_miss["hard_filter_pass"] is np.bool_(False) or r_miss["hard_filter_pass"] is False
    assert r_miss["universe_pass"] is np.bool_(False) or r_miss["universe_pass"] is False
    assert pd.isna(r_miss["score"]) and r_miss["score_quality"] == "missing"
    assert r_miss["score_coverage"] == "0/5" and r_miss["filter_missing_count"] >= 7

    assert r_part["score_quality"] == "partial" and r_part["score_coverage"] == "1/5"
    assert pd.isna(r_part["score_val"]) and pd.isna(r_part["score_roe"])
    assert r_part["hard_filter_pass"] is np.bool_(False) or r_part["hard_filter_pass"] is False
    assert r_part["rule_version"] == RULE_VERSION
    checks = json.loads(r_part["filter_checks_json"])
    assert any(c["status"] == "missing" and c["field"] == "pe_ttm" for c in checks)


def test_dividend_last_good_protection_and_wal(tmp_path: Path) -> None:
    db = DividendDB(db_path=tmp_path / "lg.db")
    db.init_schema()
    with db._connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"

    df1 = pd.DataFrame([
        {"code": "600900", "report_year": "2025", "cash_div_per_share": 0.94, "ex_dividend_date": "2026-07-01", "payout_ratio_pct": 70.0, "plan_desc": "年报"},
        {"code": "601398", "report_year": "2025", "cash_div_per_share": 0.31, "ex_dividend_date": "2026-07-10", "payout_ratio_pct": 31.0, "plan_desc": "年报"},
    ])
    db.save_dividend_history(df1, replace_codes=["600900", "601398"])
    # 模拟 601398 抓取失败不在 df2 中，600900 正常返回新记录
    df2 = pd.DataFrame([
        {"code": "600900", "report_year": "2025", "cash_div_per_share": 0.95, "ex_dividend_date": "2026-07-01", "payout_ratio_pct": 71.0, "plan_desc": "年报修订"},
    ])
    db.save_dividend_history(df2, replace_codes=["600900", "601398"])
    assert len(db.read_dividend_history("601398")) == 1  # 旧数据完好保留
    assert abs(float(db.read_dividend_history("600900").iloc[0]["cash_div_per_share"]) - 0.95) < 1e-6


def test_endpoint_cooldown_circuit_breaker() -> None:
    cd = EndpointCooldown(fail_threshold=2, error_cooldown=60.0)
    cd.record_fail("/ep/a", "http_500", kind="error")
    assert cd.check("/ep/a") is None
    cd.record_fail("/ep/a", "http_500", kind="error")
    assert cd.check("/ep/a") is not None
    assert cd.check("/ep/b") is None  # 隔离不影响其他端点

    client = FuyaoClient(api_key="dummy-key", pause_seconds=0.0, max_retries=1)
    client.cooldown = EndpointCooldown(fail_threshold=1, error_cooldown=60.0)
    bad = MagicMock(status_code=500)
    bad.json.return_value = {"code": 5001, "message": "err", "request_id": "x"}
    client.session.get = MagicMock(return_value=bad)
    with pytest.raises(FuyaoAPIError):
        client.get_data("/api/test")
    snap = client.health_snapshot()
    assert "/api/test" in snap["cooling_endpoints"]
    assert "dummy-key" not in json.dumps(snap)


def test_trading_calendar_and_interior_gaps() -> None:
    assert is_trading_day(date(2026, 10, 1)) is False  # 国庆
    assert is_trading_day(date(2026, 10, 3)) is False  # 周末
    assert is_trading_day(date(2026, 10, 8)) is True
    assert market_phase(datetime(2026, 10, 8, 10, 30)) == "intraday"
    assert market_phase(datetime(2026, 10, 8, 15, 30)) == "postmarket"
    assert last_completed_trade_date(datetime(2026, 10, 8, 10, 30)) == date(2026, 9, 30)
    gaps = find_interior_gaps(["2026-10-08", "2026-10-12"])
    assert gaps == ["2026-10-09"]


def test_diff_freeze_outcomes_and_alert_cooldown(tmp_path: Path) -> None:
    db = DividendDB(db_path=tmp_path / "diff.db")
    db.init_schema()
    rules = load_screening_rules()
    wl = pd.DataFrame([{"code": "600900", "name": "长江电力", "sector": "公用事业", "sub_sector": "水电", "tier": "T1-压舱石", "business_moat": "", "target_yield_buy_pct": 4.0, "key_risk_to_watch": ""}])
    db.upsert_watchlist(wl, replace_all=True)

    # 昨日：股息率 3.2%（等待回调）；今日：股息率 4.2%（新进击球区）
    s_prev = pd.DataFrame([{"code": "600900", "name": "长江电力", "trade_date": "2026-01-05", "price": 30.0, "dy_fy_pct": 3.2, "dividend_yield_pct": 3.2, "consecutive_div_years": 15, "pe_ttm": 20.0, "payout_ratio_pct": 70.0, "official_roe_pct": 14.0, "market_cap_billion": 7000.0, "list_date": "2003-11-18"}])
    s_cur = pd.DataFrame([{"code": "600900", "name": "长江电力", "trade_date": "2026-01-06", "price": 24.0, "dy_fy_pct": 4.2, "dividend_yield_pct": 4.2, "consecutive_div_years": 15, "pe_ttm": 16.0, "payout_ratio_pct": 70.0, "official_roe_pct": 14.0, "market_cap_billion": 6000.0, "list_date": "2003-11-18"}])
    db.save_market_snapshots(s_prev, snapshot_date="2026-01-05")
    db.save_market_snapshots(s_cur, snapshot_date="2026-01-06")

    cur_scored = DividendScreener(rules).score_dataframe(s_cur.assign(sector="公用事业", target_yield_buy_pct=4.0))
    diff = compute_snapshot_diff(db, cur_scored, rules)
    assert diff["has_baseline"] is True
    assert any(e["event_type"] == "enter_hit" for e in diff["events"])

    # 幂等写入
    assert persist_signal_events(db, diff["events"]) == 1
    assert persist_signal_events(db, diff["events"]) == 0

    # 后验评估：放入足够前复权日 K，验证 30d/90d 评估成功且 <30 样本门槛阻止给出虚假胜率
    from src.signal_outcomes import evaluate_signal_outcomes, get_outcomes_summary

    dates = pd.date_range("2026-01-05", "2026-06-01", freq="B")
    upsert_price_history(db, [{"code": "600900", "trade_date": d.strftime("%Y-%m-%d"), "close_price": 24.0 + i * 0.05} for i, d in enumerate(dates)], adjust="forward")
    evaluate_signal_outcomes(db, as_of=date(2026, 6, 1))
    summary = get_outcomes_summary(db)
    s30 = next(x for x in summary["stats"] if x["event_type"] == "enter_hit" and x["horizon_days"] == 30)
    assert s30["completed_samples"] == 1
    assert s30["sample_sufficient"] is False and s30["avg_total_return_pct"] is None

    # 边缘告警 dry-run
    al = dispatch_edge_alerts(db, diff["events"], "2026-01-06", dry_run=True)
    assert al["status"] == "dry_run" and al["pending_count"] == 1
    assert "新进击球区" in al["preview"]


def test_announcements_classify_and_diagnostics(tmp_path: Path) -> None:
    cat, tags = classify_notice_title("关于控股股东减持股份计划公告")
    assert cat == "risk" and "股东减持风险" in tags
    cat2, tags2 = classify_notice_title("2025年度权益分派实施公告")
    assert cat2 == "dividend_or_positive" and "派息实施落地" in tags2

    db = DividendDB(db_path=tmp_path / "diag.db")
    db.init_schema()
    assert read_cached_announcement_check(db, "600900")["status"] == "not_checked"
    save_pipeline_run(db, {"trace_id": "t1", "mode": "offline", "status": "ok", "total_codes": 10, "updated_div_codes": 10, "stale_div_codes": 0, "duration_sec": 1.2})
    ov = build_data_overview(db)
    assert ov["recent_runs"][0]["trace_id"] == "t1"
    assert "api_key" not in json.dumps(ov).lower()


def test_simsun_excel_v4_columns_and_mcp_protocol(tmp_path: Path) -> None:
    out_xlsx = tmp_path / "v4_simsun.xlsx"
    df = DividendScreener(load_screening_rules()).score_dataframe(
        pd.DataFrame([{"code": "600900", "name": "长江电力", "sector": "公用事业", "dy_fy_pct": 3.8, "consecutive_div_years": 20}])
    )
    export_workbench_excel(df, pd.DataFrame([{"赛道": "公用事业", "数量": 1}]), output_path=out_xlsx)
    wb = openpyxl.load_workbook(out_xlsx)
    non_simsun = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None and c.font.name != "SimSun")
    assert non_simsun == 0
    headers = [c.value for c in wb["核心红利池看板"][1]]
    assert "评分有效维度" in headers and "规则版本" in headers

    # MCP stdio 协议实测（子进程确保 stdout 仅输出合法 JSON-RPC）
    reqs = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_red_flag_warnings", "arguments": {"kind": "hard", "limit": 5}}}),
    ]) + "\n"
    proc = subprocess.run([sys.executable, "-m", "src.mcp_server"], input=reqs, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert proc.returncode == 0
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 3
    msgs = [json.loads(ln) for ln in lines]
    assert msgs[0]["result"]["serverInfo"]["name"] == "dividend-research-workbench"
    assert len(msgs[1]["result"]["tools"]) == 4
    assert msgs[2]["result"]["isError"] is False


def test_http_endpoints_and_path_traversal_guard() -> None:
    invalidate_cache()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), DividendHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        for ep in ("/api/dashboard", "/api/data/overview", "/api/changes", "/api/signals/outcomes"):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{ep}", timeout=10) as r:
                assert r.status == 200
                data = json.loads(r.read().decode("utf-8"))
                assert isinstance(data, dict)
        # 路径穿越防护：尝试访问 .env.local 必须返回 404 且不返回文件内容
        req = urllib.request.Request(f"http://127.0.0.1:{port}/../.env.local")
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req, timeout=5)
        assert ei.value.code == 404
        # 再次请求告警预览
        preq = urllib.request.Request(f"http://127.0.0.1:{port}/api/alerts/test", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(preq, timeout=10) as r:
            assert r.status == 200
            assert json.loads(r.read().decode("utf-8"))["ok"] is True
    finally:
        srv.shutdown()
        srv.server_close()
