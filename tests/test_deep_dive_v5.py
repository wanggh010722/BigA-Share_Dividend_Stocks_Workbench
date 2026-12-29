"""V5 资深研究员深度透视与交互式红利 K 线图回归测试。"""
from __future__ import annotations

import io
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

from server.app import DividendHandler, invalidate_cache
from src.database import DividendDB
from src.db_cache import upsert_financial_annual, upsert_price_history
from src.deep_analysis import build_deep_analysis
from src.kline_service import build_kline_payload
from src.stock_report_exporter import export_stock_excel_bytes, export_stock_markdown


def _sample_data():
    stock = {
        "code": "600900", "name": "长江电力", "sector": "公用事业", "tier": "T1",
        "trade_date": "2026-12-25", "price": 25.0, "dps_fy": 1.0, "dy_fy_pct": 4.0,
        "dy_3y_avg_pct": 3.8, "effective_target_yield_pct": 3.55, "payout_ratio_pct": 70.0,
        "official_roe_pct": 15.5, "dy_pct_rank_5y": 78.0, "px_pct_rank_5y": 42.0,
        "dy_spread_pct": 2.45, "consecutive_div_years": 15, "dps_no_cut_ratio_5y": 100.0,
        "pe_ttm": 18.0, "pb": 2.8, "score": 76.5, "score_coverage": "5/5",
        "action_signal": "击球区(可分批攒股)", "red_flags": "无明显红旗",
    }
    scored_df = pd.DataFrame([
        stock,
        {**stock, "code": "600674", "name": "川投能源", "dy_fy_pct": 3.2, "official_roe_pct": 12.0, "score": 68.0},
        {**stock, "code": "600011", "name": "华能国际", "dy_fy_pct": 4.5, "official_roe_pct": 9.0, "score": 61.0},
    ])
    ann_df = pd.DataFrame([
        {"fiscal_year": 2022, "operating_income": 600e8, "operating_costs": 250e8, "operating_profit": 280e8, "sales_fee": 2e8, "manage_fee": 20e8, "rd_fee": 5e8, "interest_expense": 50e8, "parent_net_profit": 240e8, "basic_eps": 1.0, "ocf": 420e8, "capex": 120e8, "fcf": 300e8, "invest_cf": -150e8, "finance_cf": -200e8, "cash_on_hand": 100e8, "accounts_receivable": 60e8, "assets_total": 5000e8, "total_debt": 2800e8, "holder_equity": 2200e8, "official_wroe": 12.5, "official_deduct_wroe": 12.0},
        {"fiscal_year": 2023, "operating_income": 700e8, "operating_costs": 270e8, "operating_profit": 340e8, "sales_fee": 2e8, "manage_fee": 21e8, "rd_fee": 6e8, "interest_expense": 48e8, "parent_net_profit": 280e8, "basic_eps": 1.15, "ocf": 510e8, "capex": 130e8, "fcf": 380e8, "invest_cf": -140e8, "finance_cf": -220e8, "cash_on_hand": 90e8, "accounts_receivable": 65e8, "assets_total": 5200e8, "total_debt": 2850e8, "holder_equity": 2350e8, "official_wroe": 13.8, "official_deduct_wroe": 13.3},
        {"fiscal_year": 2024, "operating_income": 800e8, "operating_costs": 300e8, "operating_profit": 400e8, "sales_fee": 2e8, "manage_fee": 22e8, "rd_fee": 7e8, "interest_expense": 45e8, "parent_net_profit": 325e8, "basic_eps": 1.32, "ocf": 590e8, "capex": 140e8, "fcf": 450e8, "invest_cf": -160e8, "finance_cf": -250e8, "cash_on_hand": 80e8, "accounts_receivable": 70e8, "assets_total": 5400e8, "total_debt": 2900e8, "holder_equity": 2500e8, "official_wroe": 15.5, "official_deduct_wroe": 15.0},
    ])
    div_df = pd.DataFrame([
        {"report_year": "2022", "cash_div_per_share": 0.80, "ex_dividend_date": "2023-07-01", "payout_ratio_pct": 80.0, "plan_desc": "年报"},
        {"report_year": "2023", "cash_div_per_share": 0.85, "ex_dividend_date": "2024-07-01", "payout_ratio_pct": 74.0, "plan_desc": "年报"},
        {"report_year": "2024", "cash_div_per_share": 1.00, "ex_dividend_date": "2025-07-01", "payout_ratio_pct": 75.8, "plan_desc": "年报"},
    ])
    dates = pd.date_range("2022-01-03", periods=500, freq="B")
    close_f = np.linspace(18.0, 25.0, 500)
    close_n = np.linspace(20.0, 25.0, 500)
    px_fwd = pd.DataFrame({"trade_date": dates.strftime("%Y-%m-%d"), "close_price": close_f})
    px_none = pd.DataFrame({"trade_date": dates.strftime("%Y-%m-%d"), "close_price": close_n})
    return stock, scored_df, ann_df, div_df, px_fwd, px_none


def test_deep_analysis_non_fin_and_fin() -> None:
    stock, scored_df, ann_df, div_df, px_fwd, px_none = _sample_data()
    deep = build_deep_analysis(stock, scored_df, ann_df, div_df, px_fwd, px_none, rf_yield=1.55, note={"custom_target_yield": 4.2})
    assert deep["is_financial"] is False and deep["has_extended_financials"] is True
    assert len(deep["cashflow_waterfall"]) == 3 and deep["cashflow_waterfall"][-1]["fcf_bn"] == 450.0
    assert len(deep["dupont_quality"]) == 3 and deep["dupont_quality"][-1]["gross_margin_pct"] == 62.5
    assert deep["dupont_quality"][-1]["ocf_to_np"] > 1.5
    assert deep["valuation_stress"]["effective_target_yield_pct"] == 4.2
    assert len(deep["valuation_stress"]["stress_matrix"]) == 3
    assert deep["return_drawdown_5y"]["available"] is True
    assert deep["return_drawdown_5y"]["div_cagr_contrib_pct"] > 0
    assert deep["peer_comparison"]["peer_count"] == 3
    assert any(r["field"] == "score" and r["rank"] == 1 for r in deep["peer_comparison"]["ranks"])

    # 金融股自动切换内生资本视角
    fin_stock = {**stock, "code": "601398", "name": "工商银行", "sector": "银行", "pb": 0.65, "official_roe_pct": 10.2}
    deep_fin = build_deep_analysis(fin_stock, scored_df, ann_df, div_df, px_fwd, px_none, rf_yield=1.55)
    assert deep_fin["is_financial"] is True
    assert "retained_capital_rate_pct" in deep_fin["cashflow_waterfall"][-1]

    # 单股 Markdown 与全宋体 Excel 导出
    detail = {"stock": stock, "deep": deep, "note": {"stance": "持有收息"}, "dividends": div_df.to_dict(orient="records")}
    md = export_stock_markdown(detail)
    assert "长江电力" in md and "杜邦三因子" in md and "核心支撑证据" in md
    xlsx_bytes = export_stock_excel_bytes(detail)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert "红利压力测试" in wb.sheetnames and "杜邦与盈利质量" in wb.sheetnames
    non_simsun = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None and c.font.name != "SimSun")
    assert non_simsun == 0


def test_kline_service_and_note_persistence(tmp_path: Path) -> None:
    db = DividendDB(db_path=tmp_path / "kl.db")
    db.init_schema()
    dates = pd.date_range("2025-01-02", periods=120, freq="B")
    rows = [
        {"code": "600900", "trade_date": d.strftime("%Y-%m-%d"), "open_price": 24.0 + i * 0.02, "high_price": 24.5 + i * 0.02, "low_price": 23.8 + i * 0.02, "close_price": 24.2 + i * 0.02, "volume": 1000000 + i * 1000, "amount": 2.4e7}
        for i, d in enumerate(dates)
    ]
    upsert_price_history(db, rows, adjust="none")
    db.save_dividend_history(pd.DataFrame([{"code": "600900", "report_year": "2024", "cash_div_per_share": 0.94, "ex_dividend_date": dates[60].strftime("%Y-%m-%d"), "payout_ratio_pct": 70.0, "plan_desc": "2024年报"}]))

    sr = {"name": "长江电力", "dps_fy": 0.94, "effective_target_yield_pct": 3.55}
    kd = build_kline_payload(db, "600900", sr, adjust="none", freq="daily", range_key="1y", custom_target_yield=4.0)
    assert kd["has_ohlcv"] is True and len(kd["bars"]) == 120
    assert kd["ref_lines"]["buy_target_price"] == 23.5
    assert len(kd["div_markers"]) == 1

    kw = build_kline_payload(db, "600900", sr, adjust="none", freq="weekly", range_key="1y")
    assert kw["freq"] == "weekly" and 20 <= len(kw["bars"]) <= 30

    saved = db.save_research_note("600900", stance="持有收息", thesis="水电压舱石", falsification="分红下调", custom_target_yield=4.0)
    assert saved["stance"] == "持有收息" and saved["custom_target_yield"] == 4.0


def test_http_kline_export_and_deep_detail_endpoints() -> None:
    invalidate_cache()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), DividendHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/dashboard", timeout=10) as r:
            dash = json.loads(r.read().decode("utf-8"))
        code = dash["watchlist"][0]["code"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stock/{code}", timeout=10) as r:
            dt = json.loads(r.read().decode("utf-8"))
            assert "deep" in dt and "note" in dt
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stock/{code}/kline?adjust=forward&freq=daily&range=1y", timeout=10) as r:
            kl = json.loads(r.read().decode("utf-8"))
            assert "bars" in kl and "ref_lines" in kl
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stock/{code}/export?format=md", timeout=10) as r:
            assert r.status == 200 and "红利深度研究简报" in r.read().decode("utf-8")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stock/{code}/export?format=xlsx", timeout=10) as r:
            assert r.status == 200 and len(r.read()) > 1000
    finally:
        srv.shutdown()
        srv.server_close()
