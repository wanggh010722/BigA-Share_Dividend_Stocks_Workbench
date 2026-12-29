"""V2 全量单元测试：双轨分红、动态利差、现金垫平滑、官方缓存、回测与宋体导出。"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import openpyxl
import pandas as pd
import pytest

from src.backtest import calc_nav_metrics
from src.config_loader import load_core_watchlist, load_screening_rules
from src.data_history import compute_multi_window_metrics
from src.database import DividendDB
from src.db_cache import (
    get_cached_indicator_map,
    read_price_history,
    upsert_financial_annual,
    upsert_price_history,
)
from src.dividend_metrics import compute_dual_track_dividends, parse_cash_div_per_share, to_thscode
from src.fuyao_client import FuyaoAuthError, FuyaoClient, FuyaoDailyLimitError
from src.portfolio import evaluate_portfolio, get_a_share_dividend_tax_rate, simulate_dividend_compounding
from src.report_exporter import export_workbench_excel
from src.screener import DividendScreener


def test_watchlist_v2_integrity() -> None:
    df = load_core_watchlist()
    assert len(df) == 60
    assert df["code"].str.len().eq(6).all()
    assert df["code"].is_unique
    assert "600007" in set(df["code"]) and "000538" in set(df["code"]) and "601318" in set(df["code"])
    assert "601985" not in set(df["code"]) and "600050" not in set(df["code"])


def test_dual_track_dividend_prevents_inflation() -> None:
    assert to_thscode("600900") == "600900.SH"
    assert to_thscode("920000") == "920000.BJ"
    assert parse_cash_div_per_share("每10股派发现金红利4.89元") == 0.489
    assert parse_cash_div_per_share("10送1股派10元(含税)") == 1.0
    assert parse_cash_div_per_share("10转3.5股派2.1元(含税)") == 0.21
    assert parse_cash_div_per_share("10送1股转增2股派5元(含税)") == 0.5

    # 模拟成都银行：2025年报 0.921 + 2026新增中报 0.489（若用365天会虚高至 1.410）
    hist = pd.DataFrame([
        {"report_year": "2026", "cash_div_per_share": 0.489, "ex_dividend_date": "2026-09-18", "payout_ratio_pct": 16.0, "total_div_yuan": 20e8, "plan_desc": "2026中报 10派4.89元 [实施方案]"},
        {"report_year": "2025", "cash_div_per_share": 0.921, "ex_dividend_date": "2026-07-13", "payout_ratio_pct": 30.0, "total_div_yuan": 38e8, "plan_desc": "2025年报 10派9.21元 [实施方案]"},
        {"report_year": "2024", "cash_div_per_share": 0.891, "ex_dividend_date": "2025-07-28", "payout_ratio_pct": 29.0, "total_div_yuan": 35e8, "plan_desc": "2024年报 10派8.91元 [实施方案]"},
        {"report_year": "2023", "cash_div_per_share": 0.8968, "ex_dividend_date": "2024-07-05", "payout_ratio_pct": 29.0, "total_div_yuan": 34e8, "plan_desc": "2023年报 10派8.97元 [实施方案]"},
    ])
    m = compute_dual_track_dividends(hist, price=20.0, as_of=date(2026, 12, 26), has_true_report_year=True)
    assert m["div_fy_year"] == 2025
    assert abs(m["dps_fy"] - 0.921) < 1e-6
    assert abs(m["dy_fy_pct"] - 4.61) < 0.02
    assert abs(m["dps_365d"] - 1.410) < 1e-6
    assert "新增中期分红" in m["div_freq_shift"]
    assert m["dps_no_cut_ratio_5y"] == 100.0
    assert m["dps_cagr_5y_pct"] > 0

    # 多笔分红（中报+年报）不得直接累加不同分母的 payout_ratio_pct
    multi = pd.DataFrame([
        {"report_year": "2025", "cash_div_per_share": 0.5, "ex_dividend_date": "2025-09-11", "payout_ratio_pct": 57.47, "plan_desc": "2025中报 [实施方案]"},
        {"report_year": "2025", "cash_div_per_share": 2.0, "ex_dividend_date": "2026-05-15", "payout_ratio_pct": 79.68, "plan_desc": "2025年报 [实施方案]"},
    ])
    mm = compute_dual_track_dividends(multi, price=34.0, as_of=date(2026, 12, 26), has_true_report_year=True)
    assert pd.isna(mm["payout_fy_pct"])


def test_screener_v2_dynamic_spread_and_cushion() -> None:
    rules = load_screening_rules()
    sc = DividendScreener(rules)
    sample = pd.DataFrame([
        {
            "code": "600900", "name": "长江电力", "sector": "公用事业",
            "dy_fy_pct": 3.8, "dividend_yield_pct": 3.8, "target_yield_buy_pct": None,
            "consecutive_div_years": 20, "dps_cagr_5y_pct": 5.0, "dps_no_cut_ratio_5y": 100.0,
            "fcf_to_dividend": 0.6, "fcf_3y_to_div_3y": 1.4, "cash_to_div_years": 2.5,
            "official_roe_pct": 15.9, "official_roe_avg_3y_pct": 14.8,
            "dy_pct_rank_5y": 80.0, "pe_pct_rank_5y": 20.0,
            "pe_ttm": 20.0, "payout_ratio_pct": 70.0, "profit_yoy_pct": 5.0,
            "debt_ratio_pct": 58.0, "market_cap_billion": 7500.0, "list_date": "2003-11-18",
        },
        {
            "code": "601825", "name": "沪农商行", "sector": "未分类",
            "dy_fy_pct": 5.0, "dividend_yield_pct": 5.0, "target_yield_buy_pct": 4.8,
            "consecutive_div_years": 5, "fcf_to_dividend": -2.9, "fcf_3y_to_div_3y": -2.0,
            "official_roe_pct": 9.8, "pe_ttm": 7.5, "payout_ratio_pct": 32.0,
            "profit_yoy_pct": 2.0, "debt_ratio_pct": 92.0, "market_cap_billion": 900.0,
        },
    ])
    res = sc.score_dataframe(sample)
    yp = res[res["code"] == "600900"].iloc[0]
    sh_b = res[res["code"] == "601825"].iloc[0]
    assert yp["target_yield_source"] == "动态利差锚"
    assert yp["red_flag_count"] == 0 and "单年CAPEX偏高" in yp["watch_notes"]
    assert yp["score_val"] == 80.0  # 0.6*80 + 0.4*(100-20)
    assert sh_b["red_flag_count"] == 0  # 农商行正确识别为金融股，不误杀 FCF/负债率


def test_compounding_and_portfolio_eval() -> None:
    assert get_a_share_dividend_tax_rate(20) == 0.20
    assert get_a_share_dividend_tax_rate(180) == 0.10
    assert get_a_share_dividend_tax_rate(400) == 0.0
    sim = simulate_dividend_compounding(100000, 10.0, 5.0, 3.0, 2.0, 10000, 5, 0.0)
    assert sim.iloc[0]["成本股息率_YoC(%)"] == 5.0

    holdings = pd.DataFrame([{"code": "600900", "name": "长江电力", "shares": 100, "avg_cost": 25.0}])
    mkt = pd.DataFrame([{"code": "600900", "price": 30.0, "dividend_yield_pct": np.nan, "dps_ttm": np.nan, "sector": "公用事业", "tier": "T1", "action_signal": "待补齐"}])
    ev = evaluate_portfolio(holdings, mkt)
    assert pd.isna(ev.iloc[0]["est_annual_dividend"]) and pd.isna(ev.iloc[0]["yield_on_cost_pct"])


def test_fuyao_client_contract_and_limits() -> None:
    client = FuyaoClient(api_key="dummy-test-key", pause_seconds=0.0, max_retries=1)
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {"code": 0, "message": "success", "request_id": "r1", "data": {"item": [{"ticker": "600519", "last_price": 1500.0}]}}
    client.session.get = MagicMock(return_value=ok_resp)
    assert client.test_connection("600519.SH")["ok"] is True

    daily_resp = MagicMock(status_code=429)
    daily_resp.json.return_value = {"code": 4001, "message": "daily_limited", "request_id": "r2", "data": None}
    client.session.get = MagicMock(return_value=daily_resp)
    with pytest.raises(FuyaoDailyLimitError):
        client.get_data("/api/a-share/prices/snapshot", {"thscodes": "600519.SH"})

    client2 = FuyaoClient(api_key="dummy-test-key", pause_seconds=0.0, max_retries=1)
    auth_resp = MagicMock(status_code=401)
    auth_resp.json.return_value = {"code": 2003, "message": "invalid key", "request_id": "r3", "data": None}
    client2.session.get = MagicMock(return_value=auth_resp)
    with pytest.raises(FuyaoAuthError):
        client2.get_data("/api/a-share/prices/snapshot", {"thscodes": "600519.SH"})


def test_db_cache_backtest_metrics_and_simsun_excel(tmp_path: Path) -> None:
    db = DividendDB(db_path=tmp_path / "test_v2.db")
    db.init_schema()
    upsert_financial_annual(db, [{"code": "600900", "fiscal_year": 2025, "official_wroe": 15.9, "official_deduct_wroe": 15.41, "official_debt_ratio": 58.27}])
    cmap = get_cached_indicator_map(db, ["600900"])
    assert cmap[("600900", 2025)]["official_wroe"] == 15.9

    upsert_price_history(db, [{"code": "600900", "trade_date": "2026-12-25", "close_price": 30.91}], adjust="none")
    assert len(read_price_history(db, "600900", adjust="none")) == 1

    idx = pd.date_range("2025-01-01", periods=100, freq="B")
    nav = pd.Series(np.linspace(1.0, 1.2, 100), index=idx)
    bm = calc_nav_metrics(nav)
    assert bm["总收益率%"] == 20.0 and bm["最大回撤%"] == 0.0

    out_xlsx = tmp_path / "v3.xlsx"
    wl = load_core_watchlist().head(3)
    scored = DividendScreener(load_screening_rules()).score_dataframe(wl.assign(dividend_yield_pct=4.5, consecutive_div_years=10))
    export_workbench_excel(scored, pd.DataFrame([{"赛道": "公用事业", "数": 3}]), output_path=out_xlsx)
    wb = openpyxl.load_workbook(out_xlsx)
    assert wb["核心红利池看板"]["A1"].font.name == "SimSun"
    assert "双指数动态雷达池" not in wb.sheetnames
    assert "个人攒股台账" not in wb.sheetnames and "历史回测对比" not in wb.sheetnames

    # 测试 1/3/5 年股价分位、股息率分位、波动回撤与股债息差
    dates = pd.date_range("2021-12-01", periods=1260, freq="B")
    px_fwd = pd.DataFrame({"trade_date": dates.strftime("%Y-%m-%d"), "close_price": np.linspace(10.0, 20.0, 1260)})
    px_none = pd.DataFrame({"trade_date": dates.strftime("%Y-%m-%d"), "close_price": np.linspace(10.0, 20.0, 1260)})
    dps_map = {2020: 0.5, 2021: 0.5, 2022: 0.6, 2023: 0.7, 2024: 0.8, 2025: 1.0}
    eps_map = {2020: 1.0, 2021: 1.0, 2022: 1.2, 2023: 1.4, 2024: 1.6, 2025: 2.0}
    mw = compute_multi_window_metrics(px_none, px_fwd, dps_map, eps_map, current_dy=5.0, current_pe=10.0, rf_yield_pct=1.55)
    assert mw["px_pct_rank_1y"] == 100.0 and mw["px_pct_rank_5y"] == 100.0
    assert mw["dy_pct_rank_5y"] is not None and mw["dy_spread_pct"] == 3.45
    assert mw["earnings_yield_spread_pct"] == 8.45 and mw["drawdown_52w_high_pct"] == 0.0
    assert mw["vol_1y_pct"] is not None and mw["dy_3y_avg_pct"] is not None

    vid = db.save_view("测试高息视图", '{"minDy": 5}')
    assert len(db.read_saved_views()) == 1
    db.delete_view(vid)
    assert len(db.read_saved_views()) == 0
