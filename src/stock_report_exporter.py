"""单股资深研究员深度研报导出（支持 Markdown 简报与多表全宋体 SimSun Excel 底稿）。"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Any, Dict, List

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

FONT_FAMILY = "SimSun"


def _fmt(v: Any, suf: str = "", dec: int = 2) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "-"
    try:
        return f"{float(v):.{dec}f}{suf}"
    except (TypeError, ValueError):
        return str(v)


def export_stock_markdown(detail: Dict[str, Any]) -> str:
    s = detail["stock"]
    deep = detail.get("deep") or {}
    note = detail.get("note") or {}
    ret5 = deep.get("return_drawdown_5y") or {}
    peer = deep.get("peer_comparison") or {}
    brief = deep.get("diagnosis_brief") or {}
    vs = deep.get("valuation_stress") or {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines: List[str] = [
        f"# {s.get('name')}（{s.get('code')}）红利深度研究简报",
        "",
        f"- 生成时间：{now} ｜ 行情日期：{s.get('trade_date', '-')} ｜ 一级赛道：{s.get('sector', '-')} ｜ 规则版本：{s.get('rule_version', '-')}",
        f"- 最新价：{_fmt(s.get('price'), ' 元')} ｜ 财年股息率：{_fmt(s.get('dy_fy_pct'), '%')}（365天对照 {_fmt(s.get('dy_365d_pct'), '%')}）｜ 动态买点：{_fmt(s.get('effective_target_yield_pct'), '%')}",
        f"- 五维综合分：{_fmt(s.get('score'), '', 1)}（有效维度 {s.get('score_coverage', '-')}）｜ 操作信号：{s.get('action_signal', '-')} ｜ 硬红旗：{s.get('red_flags', '-')}",
        "",
        "## 一、确定性多空体检（observed）",
        "### 核心支撑证据",
        *([f"- {x}" for x in brief.get("strengths") or []] or ["- 暂无显著定量亮点"]),
        "### 反例与隐性风险",
        *([f"- {x}" for x in brief.get("counter_examples") or []] or ["- 暂未检出额外定量反例"]),
        "### 财报跟踪核查清单",
        *([f"- {x}" for x in brief.get("watch_checklist") or []]),
        "",
        "## 二、近 5 年含息回报拆解与深度回撤",
        f"- 统计区间：{ret5.get('start_date', '-')} 至 {ret5.get('end_date', '-')}（{ret5.get('trading_days', 0)} 交易日）",
        f"- 含息前复权总回报：{_fmt(ret5.get('total_return_fwd_pct'), '%')}（年化 {_fmt(ret5.get('cagr_fwd_pct'), '%')}）｜ 纯股价年化：{_fmt(ret5.get('cagr_price_pct'), '%')} ｜ 股息复利年化贡献：{_fmt(ret5.get('div_cagr_contrib_pct'), '%')}（占总回报 {_fmt(ret5.get('div_share_of_total_pct'), '%', 1)}）",
        f"- 近 5 年最大回撤：{_fmt(ret5.get('max_dd_5y_pct'), '%')}（{ret5.get('dd_peak_date', '-')} 至 {ret5.get('dd_trough_date', '-')}）｜ 修复日期：{ret5.get('dd_recovery_date', '-')}（耗时 {ret5.get('dd_recovery_days') if ret5.get('dd_recovery_days') is not None else '-'} 交易日）",
        "",
        "## 三、同赛道横截面定位",
        f"- 赛道：{peer.get('sector', '-')}（合并池同行共 {peer.get('peer_count', 0)} 只）",
        *[f"- {r['label']}：{_fmt(r['value'], r['suffix'])} vs 同行中位数 {_fmt(r['median'], r['suffix'])}（第 {r['rank']}/{r['total']} 名）" for r in peer.get("ranks") or []],
        "",
        "## 四、杜邦三因子与盈利含金量",
        f"- 驱动归因：{deep.get('dupont_driver', '-')}",
        "| 财年 | ROE(%) | 扣非ROE(%) | 净利率(%) | 周转率 | 权益乘数 | 毛利率(%) | 净现比 | 应收/营收(%) | 负债率(%) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *[
            f"| {r['fiscal_year']} | {_fmt(r.get('roe_pct'))} | {_fmt(r.get('deduct_roe_pct'))} | {_fmt(r.get('net_margin_pct'))} | {_fmt(r.get('asset_turnover'), '', 3)} | {_fmt(r.get('equity_multiplier'))} | {_fmt(r.get('gross_margin_pct'))} | {_fmt(r.get('ocf_to_np'))} | {_fmt(r.get('ar_to_rev_pct'), '', 1)} | {_fmt(r.get('debt_ratio_pct'), '', 1)} |"
            for r in deep.get("dupont_quality") or []
        ],
        "",
        "## 五、目标买点反推与情景压力测试",
        f"> {vs.get('disclaimer', '')}",
        "| 估值情景 | 目标股息率(%) | 财年DPS目标价 | 距现价空间(%) | 3年平滑目标价 | 状态 |",
        "|---|---:|---:|---:|---:|---|",
        *[
            f"| {r['scenario']} | {_fmt(r['target_yield_pct'])} | {_fmt(r['target_price_fy'])} | {_fmt(r['gap_to_price_pct'])} | {_fmt(r.get('target_price_3y_smooth'))} | {r['status']} |"
            for r in vs.get("reverse_targets") or []
        ],
        "",
        "## 六、研究员底稿笔记",
        f"- 研究立场：{note.get('stance') or '未填写'} ｜ 个人目标买点：{_fmt(note.get('custom_target_yield'), '%')}",
        f"- 核心逻辑：{note.get('thesis') or s.get('business_moat') or '-'}",
        f"- 证伪红线：{note.get('falsification') or s.get('key_risk_to_watch') or '-'}",
        f"- 跟踪催化：{note.get('catalysts') or '-'}",
        "",
        "注：本简报由本地数仓确定性指标与情景假设测算生成，仅供研究参考，不构成投资建议。",
    ]
    return "\n".join(lines)


def _style_ws(ws) -> None:
    fill = PatternFill(start_color="691D28", end_color="691D28", fill_type="solid")
    hfont = Font(name=FONT_FAMILY, size=10, bold=True, color="FFFFFF")
    bfont = Font(name=FONT_FAMILY, size=10)
    ws.freeze_panes = "A2"
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = fill
        cell.font = hfont
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = bfont
            cell.alignment = Alignment(vertical="center")
    for idx, col in enumerate(ws.columns, start=1):
        mlen = max((sum(2 if ord(ch) > 127 else 1 for ch in str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[get_column_letter(idx)].width = min(max(mlen + 3, 10), 40)


def export_stock_excel_bytes(detail: Dict[str, Any]) -> bytes:
    """生成单股多表全宋体（SimSun）Excel 研究底稿字节流。"""
    s = detail["stock"]
    deep = detail.get("deep") or {}
    vs = deep.get("valuation_stress") or {}
    ret5 = deep.get("return_drawdown_5y") or {}
    peer = deep.get("peer_comparison") or {}

    summary_rows = [
        {"项目": "股票代码 / 简称", "数值": f"{s.get('code')} {s.get('name')}"},
        {"项目": "赛道 / 梯队", "数值": f"{s.get('sector')} / {s.get('tier')}"},
        {"项目": "行情日期 / 现价(元)", "数值": f"{s.get('trade_date')} / {_fmt(s.get('price'))}"},
        {"项目": "财年股息率 / 动态买点", "数值": f"{_fmt(s.get('dy_fy_pct'), '%')} / {_fmt(s.get('effective_target_yield_pct'), '%')}"},
        {"项目": "五维分 / 覆盖 / 信号", "数值": f"{_fmt(s.get('score'), '', 1)} / {s.get('score_coverage')} / {s.get('action_signal')}"},
        {"项目": "5年含息年化 / 纯价年化 / 股息贡献", "数值": f"{_fmt(ret5.get('cagr_fwd_pct'), '%')} / {_fmt(ret5.get('cagr_price_pct'), '%')} / {_fmt(ret5.get('div_cagr_contrib_pct'), '%')}"},
        {"项目": "5年最大回撤 / 区间 / 修复", "数值": f"{_fmt(ret5.get('max_dd_5y_pct'), '%')} / {ret5.get('dd_peak_date')}~{ret5.get('dd_trough_date')} / {ret5.get('dd_recovery_date')}"},
        {"项目": "杜邦变动主驱动", "数值": deep.get("dupont_driver", "-")},
        {"项目": "排雷红旗", "数值": s.get("red_flags", "-")},
    ]

    stress_flat = []
    for row in vs.get("stress_matrix") or []:
        rec = {"派息率情景": row["payout_label"], "假设派息率(%)": row["assumed_payout_pct"]}
        for c in row["cells"]:
            rec[f"盈利{c['profit_shock_pct']:+d}%隐含股息(%)"] = c["implied_yield_pct"]
        stress_flat.append(rec)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(summary_rows).to_excel(writer, sheet_name="研究摘要", index=False)
        pd.DataFrame(deep.get("cashflow_waterfall") or [{"提示": "暂无年报缓存"}]).to_excel(writer, sheet_name="现金流与分红瀑布", index=False)
        pd.DataFrame(deep.get("dupont_quality") or [{"提示": "暂无杜邦缓存"}]).to_excel(writer, sheet_name="杜邦与盈利质量", index=False)
        pd.DataFrame(vs.get("reverse_targets") or [{"提示": "暂无目标价反推"}]).to_excel(writer, sheet_name="估值反推", index=False)
        pd.DataFrame(stress_flat or [{"提示": "暂无压力测试"}]).to_excel(writer, sheet_name="红利压力测试", index=False)
        pd.DataFrame(peer.get("peers") or [{"提示": "暂无同行对比"}]).to_excel(writer, sheet_name="同赛道同行对比", index=False)
        pd.DataFrame(detail.get("dividends") or [{"提示": "暂无分红历史"}]).to_excel(writer, sheet_name="历史分红明细", index=False)
        for ws in writer.sheets.values():
            _style_ws(ws)
    return buf.getvalue()
