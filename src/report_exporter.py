"""红利研究院 - 结构化 Excel 研究看板导出器（统一宋体 SimSun + 合并全池 3 张业务表）。"""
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
    "code": "股票代码", "name": "股票简称", "tier": "来源/梯队",
    "in_core_pool": "原精选池", "in_csi_div": "中证红利", "in_low_vol": "红利低波",
    "sector": "一级赛道", "sub_sector": "细分行业", "trade_date": "行情日期",
    "price": "最新价(元)", "div_fy_year": "归属财年", "dps_fy": "财年每股分红(元)",
    "dy_fy_pct": "财年股息率(%)", "dy_3y_avg_pct": "3年平滑股息率(%)",
    "dy_365d_pct": "近365天对照(%)", "dy_spread_pct": "股债息差(%)",
    "effective_target_yield_pct": "动态买点(%)", "earnings_yield_spread_pct": "盈利收益率利差(%)",
    "px_pct_rank_1y": "股价1年分位(%)", "px_pct_rank_3y": "股价3年分位(%)", "px_pct_rank_5y": "股价5年分位(%)",
    "dy_pct_rank_1y": "股息1年分位(%)", "dy_pct_rank_3y": "股息3年分位(%)", "dy_pct_rank_5y": "股息5年分位(%)",
    "pe_pct_rank_3y": "PE3年分位(%)", "pe_pct_rank_5y": "PE5年分位(%)",
    "max_dd_1y_pct": "1年最大回撤(%)", "vol_1y_pct": "1年波动率(%)",
    "drawdown_52w_high_pct": "距52周高点(%)", "rebound_52w_low_pct": "较52周低点(%)",
    "div_freq_shift": "派息节奏提示", "consecutive_div_years": "连红年数",
    "dps_cagr_5y_pct": "5年DPS增速(%)", "dps_no_cut_ratio_5y": "5年不降息比(%)",
    "payout_ratio_pct": "财年派息率(%)", "official_roe_pct": "官方加权ROE(%)",
    "official_deduct_roe_pct": "扣非ROE(%)", "roe_pct": "ROE(%)",
    "latest_report_period": "最新报告期", "profit_yoy_pct": "归母净利同比(%)",
    "revenue_yoy_pct": "营收同比(%)", "fcf_3y_to_div_3y": "3年均FCF/分红",
    "cash_to_div_years": "现金垫(年)", "debt_ratio_pct": "资产负债率(%)",
    "pe_ttm": "PE(TTM)", "pb": "PB", "market_cap_billion": "总市值(亿)",
    "score": "五维综合分", "score_coverage": "评分有效维度", "score_quality": "评分数据质量",
    "score_missing_dims": "缺失评分维度", "score_yield": "利差得分", "score_stab": "稳定得分",
    "score_fcf": "现金流得分", "score_val": "估值分位得分", "score_roe": "ROE得分",
    "red_flag_penalty": "排雷扣分", "action_signal": "操作信号",
    "hard_filter_pass": "通过硬筛选", "filter_missing_count": "硬筛选缺失项数", "filter_notes": "硬筛选说明",
    "rule_version": "规则版本",
    "red_flags": "排雷红旗", "watch_notes": "观察提示",
    "dividend_basis": "分红口径", "data_source": "数据源",
}


def _style_sheet(ws, header_fill_hex: str = "691D28") -> None:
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
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 10), 38)


def export_workbench_excel(
    scored_watchlist: pd.DataFrame,
    sector_summary: pd.DataFrame,
    output_path: Optional[Path] = None,
    warning_df: Optional[pd.DataFrame] = None,
    radar_df: Optional[pd.DataFrame] = None,
    portfolio_eval: Optional[pd.DataFrame] = None,
    meta_notes: Optional[pd.DataFrame] = None,
    backtest_summary: Optional[pd.DataFrame] = None,
) -> Path:
    """导出统一宋体（SimSun）的红利研究院 3 页精简看板（双指数已合并入核心红利池）。"""
    PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if output_path is None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        output_path = PROCESSED_DATA_DIR / f"红利研究院筛选看板_{stamp}.xlsx"

    wl_cols = [c for c in WATCHLIST_RENAME if c in scored_watchlist.columns]
    if warning_df is None and "red_flag_count" in scored_watchlist.columns:
        warning_df = scored_watchlist[
            (scored_watchlist["red_flag_count"] > 0)
            | (~scored_watchlist.get("div_freq_shift", pd.Series("", index=scored_watchlist.index)).astype(str).str.contains("稳定"))
        ].copy()

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        scored_watchlist[wl_cols].rename(columns=WATCHLIST_RENAME).to_excel(writer, sheet_name="核心红利池看板", index=False)
        sector_summary.to_excel(writer, sheet_name="赛道统计汇总", index=False)
        if warning_df is not None and not warning_df.empty:
            w_cols = [c for c in WATCHLIST_RENAME if c in warning_df.columns]
            warning_df[w_cols].rename(columns=WATCHLIST_RENAME).to_excel(writer, sheet_name="排雷预警清单", index=False)
        for sname in writer.sheets:
            _style_sheet(writer.sheets[sname])
    return output_path
