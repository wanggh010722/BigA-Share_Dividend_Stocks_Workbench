"""结构化 Excel 红利研究看板导出器（V2：统一宋体 SimSun + 中文列名 + 雷达与回测页）。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.config_loader import PROCESSED_DATA_DIR

FONT_FAMILY = "SimSun"

WATCHLIST_RENAME = {
    "code": "股票代码",
    "name": "股票简称",
    "tier": "梯队分类",
    "sector": "一级赛道",
    "sub_sector": "细分行业",
    "trade_date": "行情日期",
    "price": "最新价(元)",
    "div_fy_year": "归属财年",
    "dps_fy": "财年每股分红(元)",
    "dy_fy_pct": "财年股息率(%)",
    "dps_365d": "近365天分红(元)",
    "dy_365d_pct": "近365天股息率(%)",
    "div_freq_shift": "派息节奏提示",
    "effective_target_yield_pct": "目标买点股息率(%)",
    "target_yield_source": "买点来源",
    "consecutive_div_years": "连红年数",
    "dps_cagr_5y_pct": "5年DPS增速(%)",
    "dps_no_cut_ratio_5y": "5年不降息比(%)",
    "payout_ratio_pct": "财年派息率(%)",
    "official_roe_pct": "官方加权ROE(%)",
    "official_deduct_roe_pct": "扣非ROE(%)",
    "official_roe_avg_3y_pct": "3年均官方ROE(%)",
    "latest_report_period": "最新报告期",
    "profit_yoy_pct": "归母净利同比(%)",
    "revenue_yoy_pct": "营收同比(%)",
    "fcf_3y_to_div_3y": "3年均FCF/分红",
    "fcf_to_dividend": "单年FCF/分红",
    "cash_to_div_years": "现金垫(年)",
    "debt_ratio_pct": "资产负债率(%)",
    "pe_ttm": "PE(TTM)",
    "pb": "PB",
    "dy_pct_rank_5y": "5年股息率分位(%)",
    "pe_pct_rank_5y": "5年PE分位(%)",
    "market_cap_billion": "总市值(亿)",
    "mcap_basis": "市值口径",
    "in_csi_div": "中证红利",
    "in_low_vol": "红利低波",
    "score": "五维综合分",
    "score_yield": "利差得分",
    "score_stab": "稳定得分",
    "score_fcf": "现金流得分",
    "score_val": "估值分位得分",
    "score_roe": "ROE得分",
    "red_flag_penalty": "排雷扣分",
    "action_signal": "操作信号",
    "hard_filter_pass": "通过硬筛选",
    "filter_notes": "硬筛选说明",
    "red_flags": "排雷红旗",
    "watch_notes": "观察提示",
    "dividend_basis": "分红口径",
    "data_source": "数据源",
    "business_moat": "核心收息逻辑",
    "key_risk_to_watch": "重点盯防风险",
}

PORTFOLIO_RENAME = {
    "code": "股票代码", "name": "股票简称", "shares": "持股数量", "avg_cost": "持仓均价(元)",
    "price": "最新价(元)", "cost_basis": "总成本(元)", "market_value": "当前市值(元)",
    "pnl": "浮盈亏(元)", "pnl_pct": "收益率(%)", "dividend_yield_pct": "财年股息率(%)",
    "est_annual_dividend": "预计年收息(元)", "yield_on_cost_pct": "成本股息率YoC(%)",
    "sector": "一级赛道", "tier": "梯队分类", "action_signal": "操作信号",
    "first_buy_date": "首买日期", "notes": "备注",
}


def _style_sheet(ws, header_fill_hex: str = "1F4E78") -> None:
    header_fill = PatternFill(start_color=header_fill_hex, end_color=header_fill_hex, fill_type="solid")
    header_font = Font(name=FONT_FAMILY, size=10, bold=True, color="FFFFFF")
    body_font = Font(name=FONT_FAMILY, size=10)
    ws.freeze_panes = "A2"
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = body_font
            cell.alignment = Alignment(vertical="center")
    for col_idx, col in enumerate(ws.columns, start=1):
        max_len = 0
        for cell in col:
            val = "" if cell.value is None else str(cell.value)
            display_len = sum(2 if ord(ch) > 127 else 1 for ch in val)
            max_len = max(max_len, display_len)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 10), 40)


def export_workbench_excel(
    scored_watchlist: pd.DataFrame,
    sector_summary: pd.DataFrame,
    portfolio_eval: Optional[pd.DataFrame] = None,
    output_path: Optional[Path] = None,
    meta_notes: Optional[pd.DataFrame] = None,
    radar_df: Optional[pd.DataFrame] = None,
    backtest_summary: Optional[pd.DataFrame] = None,
) -> Path:
    """导出统一宋体（SimSun）的 V2 红利研究看板。"""
    PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if output_path is None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        output_path = PROCESSED_DATA_DIR / f"大A红利股筛选看板_V2_{stamp}.xlsx"

    wl_cols = [c for c in WATCHLIST_RENAME if c in scored_watchlist.columns]
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        scored_watchlist[wl_cols].rename(columns=WATCHLIST_RENAME).to_excel(writer, sheet_name="核心红利池V2看板", index=False)
        sector_summary.to_excel(writer, sheet_name="赛道统计汇总", index=False)
        if radar_df is not None and not radar_df.empty:
            r_cols = [c for c in WATCHLIST_RENAME if c in radar_df.columns]
            radar_df[r_cols].rename(columns=WATCHLIST_RENAME).to_excel(writer, sheet_name="双指数动态雷达池", index=False)
        if portfolio_eval is not None and not portfolio_eval.empty:
            pf_cols = [c for c in PORTFOLIO_RENAME if c in portfolio_eval.columns]
            portfolio_eval[pf_cols].rename(columns=PORTFOLIO_RENAME).to_excel(writer, sheet_name="个人攒股台账", index=False)
        if backtest_summary is not None and not backtest_summary.empty:
            backtest_summary.to_excel(writer, sheet_name="历史回测对比", index=False)
        if meta_notes is not None and not meta_notes.empty:
            meta_notes.to_excel(writer, sheet_name="数据口径与说明", index=False)
        for sname in writer.sheets:
            _style_sheet(writer.sheets[sname])
    return output_path
