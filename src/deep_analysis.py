"""资深研究员深度透视分析引擎：现金流瀑布、杜邦三因子、分红周期与确定性多空体检。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.valuation_stress import build_peer_comparison, build_valuation_and_stress, compute_5y_return_and_drawdown

FIN_KEYWORDS = ("银行", "保险", "金融", "证券", "信托", "农商行", "城商行")


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or pd.isna(v):
            return None
        val = float(v)
        return None if (np.isnan(val) or np.isinf(val)) else val
    except (TypeError, ValueError):
        return None


def _r(v: Optional[float], dec: int = 2) -> Optional[float]:
    return None if v is None else round(v, dec)


def _is_fin(stock: Dict[str, Any]) -> bool:
    txt = f"{stock.get('sector', '')} {stock.get('name', '')}"
    return any(k in txt for k in FIN_KEYWORDS)


def _build_dividend_cycle(div_df: pd.DataFrame, ann_df: pd.DataFrame) -> List[Dict[str, Any]]:
    """整理近 10 年完整归属财年 DPS、同比增速、派息率与降息标记。"""
    if div_df is None or div_df.empty:
        return []
    df = div_df.copy()
    df["yr"] = pd.to_numeric(df["report_year"], errors="coerce")
    df["dps"] = pd.to_numeric(df["cash_div_per_share"], errors="coerce")
    df = df.dropna(subset=["yr", "dps"])
    df = df[df["dps"] > 0]
    if df.empty:
        return []
    eps_map: Dict[int, float] = {}
    if ann_df is not None and not ann_df.empty:
        for _, r in ann_df.iterrows():
            yr, eps = _f(r.get("fiscal_year")), _f(r.get("basic_eps"))
            if yr and eps and eps > 0:
                eps_map[int(yr)] = eps

    grp = df.groupby("yr", as_index=False).agg(
        dps=("dps", "sum"),
        pay_count=("dps", "count"),
        single_payout=("payout_ratio_pct", lambda s: float(pd.to_numeric(s, errors="coerce").dropna().iloc[0]) if (len(s) == 1 and pd.to_numeric(s, errors="coerce").notna().any()) else np.nan),
    ).sort_values("yr")

    rows: List[Dict[str, Any]] = []
    prev_dps: Optional[float] = None
    for _, r in grp.tail(10).iterrows():
        yr = int(r["yr"])
        dps = round(float(r["dps"]), 4)
        yoy = round((dps / prev_dps - 1.0) * 100.0, 1) if (prev_dps and prev_dps > 0) else None
        is_cut = bool(prev_dps is not None and dps < prev_dps * 0.99)
        eps = eps_map.get(yr)
        payout = round(dps / eps * 100.0, 1) if (eps and eps > 0) else _r(_f(r["single_payout"]), 1)
        rows.append({
            "fiscal_year": yr, "dps": dps, "dps_yoy_pct": yoy,
            "payout_pct": payout, "pay_count": int(r["pay_count"]), "is_cut": is_cut,
        })
        prev_dps = dps
    return rows


def _build_financial_tables(
    stock: Dict[str, Any],
    ann_df: pd.DataFrame,
    div_cycle: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """构建近 4 年现金流瀑布（或金融内生资本表）与杜邦/盈利质量明细表。"""
    is_fin = _is_fin(stock)
    if ann_df is None or ann_df.empty:
        return {"is_financial": is_fin, "has_extended_cols": False, "waterfall": [], "dupont": [], "dupont_driver": "缺少多年年报缓存"}

    df = ann_df.sort_values("fiscal_year").tail(4).copy().reset_index(drop=True)
    dps_by_yr = {x["fiscal_year"]: x["dps"] for x in div_cycle}
    payout_by_yr = {x["fiscal_year"]: x["payout_pct"] for x in div_cycle}

    waterfall: List[Dict[str, Any]] = []
    dupont: List[Dict[str, Any]] = []
    has_ext = False

    prev_rev, prev_np = None, None
    for idx, r in df.iterrows():
        yr = int(r["fiscal_year"])
        rev = _f(r.get("operating_income"))
        cost = _f(r.get("operating_costs"))
        op = _f(r.get("operating_profit"))
        s_fee, m_fee, rd_fee, intr = _f(r.get("sales_fee")), _f(r.get("manage_fee")), _f(r.get("rd_fee")), _f(r.get("interest_expense"))
        np_v, eps = _f(r.get("parent_net_profit")), _f(r.get("basic_eps"))
        ocf, capex, fcf = _f(r.get("ocf")), _f(r.get("capex")), _f(r.get("fcf"))
        inv_cf, fin_cf = _f(r.get("invest_cf")), _f(r.get("finance_cf"))
        cash, ar, cur_a = _f(r.get("cash_on_hand")), _f(r.get("accounts_receivable")), _f(r.get("current_assets"))
        assets, debt, eq = _f(r.get("assets_total")), _f(r.get("total_debt")), _f(r.get("holder_equity"))
        wroe, droe = _f(r.get("official_wroe")), _f(r.get("official_deduct_wroe"))
        if any(x is not None for x in (cost, op, inv_cf, fin_cf, ar)):
            has_ext = True

        # 估算该财年实际分红总额（亿元）
        shares_est = (np_v / eps) if (np_v and eps and abs(eps) > 1e-6 and np_v > 0) else None
        dps_y = dps_by_yr.get(yr)
        div_total = (dps_y * shares_est) if (dps_y and shares_est) else None
        payout_y = payout_by_yr.get(yr) or (round(dps_y / eps * 100.0, 1) if (dps_y and eps and eps > 0) else None)

        rev_yoy = round((rev / prev_rev - 1.0) * 100.0, 1) if (rev and prev_rev and abs(prev_rev) > 1e-6) else None
        np_yoy = round((np_v / prev_np - 1.0) * 100.0, 1) if (np_v and prev_np and abs(prev_np) > 1e-6) else None
        prev_rev, prev_np = rev, np_v

        if is_fin:
            roe_use = wroe if wroe is not None else ((np_v / eq * 100.0) if (np_v and eq and eq > 0) else None)
            retained_roe = round(roe_use * (1.0 - (payout_y or 0.0) / 100.0), 2) if (roe_use is not None and payout_y is not None) else None
            waterfall.append({
                "fiscal_year": yr,
                "rev_bn": _r(rev / 1e8 if rev is not None else None),
                "rev_yoy_pct": rev_yoy,
                "np_bn": _r(np_v / 1e8 if np_v is not None else None),
                "np_yoy_pct": np_yoy,
                "official_wroe_pct": _r(wroe),
                "deduct_wroe_pct": _r(droe),
                "payout_pct": _r(payout_y, 1),
                "retained_capital_rate_pct": retained_roe,
                "div_total_bn": _r(div_total / 1e8 if div_total is not None else None),
            })
        else:
            fcf_surplus = (fcf - div_total) if (fcf is not None and div_total is not None) else None
            fcf_cov = (fcf / div_total) if (fcf is not None and div_total and div_total > 0) else None
            capex_intensity = (capex / ocf * 100.0) if (capex is not None and ocf and ocf > 0) else None
            cash_cov_yrs = (cash / div_total) if (cash is not None and div_total and div_total > 0) else None
            waterfall.append({
                "fiscal_year": yr,
                "ocf_bn": _r(ocf / 1e8 if ocf is not None else None),
                "capex_bn": _r(capex / 1e8 if capex is not None else None),
                "capex_to_ocf_pct": _r(capex_intensity, 1),
                "fcf_bn": _r(fcf / 1e8 if fcf is not None else None),
                "div_total_bn": _r(div_total / 1e8 if div_total is not None else None),
                "fcf_surplus_bn": _r(fcf_surplus / 1e8 if fcf_surplus is not None else None),
                "fcf_to_div": _r(fcf_cov, 2),
                "invest_cf_bn": _r(inv_cf / 1e8 if inv_cf is not None else None),
                "finance_cf_bn": _r(fin_cf / 1e8 if fin_cf is not None else None),
                "cash_bn": _r(cash / 1e8 if cash is not None else None),
                "cash_cov_yrs": _r(cash_cov_yrs, 1),
            })

        # 杜邦三因子 + 盈利质量
        net_margin = (np_v / rev * 100.0) if (np_v is not None and rev and rev > 0) else None
        asset_turn = (rev / assets) if (rev is not None and assets and assets > 0) else None
        eq_mult = (assets / eq) if (assets is not None and eq and eq > 0) else None
        gross_margin = ((rev - cost) / rev * 100.0) if (not is_fin and rev and rev > 0 and cost is not None) else None
        fee_sum = sum(x for x in (s_fee, m_fee, rd_fee) if x is not None)
        has_any_fee = any(x is not None for x in (s_fee, m_fee, rd_fee))
        opex_ratio = (fee_sum / rev * 100.0) if (not is_fin and has_any_fee and rev and rev > 0) else None
        ocf_to_np = (ocf / np_v) if (not is_fin and ocf is not None and np_v and np_v > 0) else None
        ar_to_rev = (ar / rev * 100.0) if (not is_fin and ar is not None and rev and rev > 0) else None
        icr = ((op + intr) / intr) if (not is_fin and op is not None and intr and intr > 1e5) else None
        debt_ratio = (debt / assets * 100.0) if (debt is not None and assets and assets > 0) else None
        roe_gap = (wroe - droe) if (wroe is not None and droe is not None) else None

        dupont.append({
            "fiscal_year": yr,
            "roe_pct": _r(wroe if wroe is not None else ((np_v / eq * 100.0) if (np_v and eq and eq > 0) else None)),
            "deduct_roe_pct": _r(droe),
            "roe_non_recurring_gap_pct": _r(roe_gap),
            "net_margin_pct": _r(net_margin),
            "asset_turnover": _r(asset_turn, 3),
            "equity_multiplier": _r(eq_mult, 2),
            "gross_margin_pct": _r(gross_margin),
            "opex_ratio_pct": _r(opex_ratio),
            "ocf_to_np": _r(ocf_to_np, 2),
            "ar_to_rev_pct": _r(ar_to_rev, 1),
            "interest_coverage": _r(icr, 1),
            "debt_ratio_pct": _r(debt_ratio, 1),
        })

    # 自动识别杜邦主驱动因素（对比最新年与最早年）
    driver = "多年指标平稳"
    if len(dupont) >= 2:
        first, last = dupont[0], dupont[-1]
        r0, r1 = first.get("roe_pct"), last.get("roe_pct")
        m0, m1 = first.get("net_margin_pct"), last.get("net_margin_pct")
        e0, e1 = first.get("equity_multiplier"), last.get("equity_multiplier")
        t0, t1 = first.get("asset_turnover"), last.get("asset_turnover")
        if r0 is not None and r1 is not None:
            dr = round(r1 - r0, 2)
            parts = []
            if m0 is not None and m1 is not None and abs(m1 - m0) >= 1.5:
                parts.append(f"净利率{'上升' if m1 > m0 else '下降'}{abs(m1 - m0):.1f}pct")
            if t0 is not None and t1 is not None and t0 > 0 and abs(t1 / t0 - 1.0) >= 0.1:
                parts.append(f"周转率{'提升' if t1 > t0 else '放缓'}{abs(t1 / t0 - 1.0) * 100:.0f}%")
            if e0 is not None and e1 is not None and abs(e1 - e0) >= 0.25:
                parts.append(f"权益乘数{'抬升' if e1 > e0 else '压降'}{abs(e1 - e0):.2f}x")
            driver = f"近{len(dupont)}年 ROE 变动 {dr:+.2f}pct（主驱动：{'、'.join(parts) if parts else '三因子小幅波动'}）"

    return {"is_financial": is_fin, "has_extended_cols": has_ext, "waterfall": waterfall, "dupont": dupont, "dupont_driver": driver}


def _build_diagnosis_brief(
    stock: Dict[str, Any],
    fin: Dict[str, Any],
    div_cycle: List[Dict[str, Any]],
    val_stress: Dict[str, Any],
    ret5y: Dict[str, Any],
    peer: Dict[str, Any],
) -> Dict[str, List[str]]:
    """纯规则确定性多空深度体检（observed，严禁凭空编造）。"""
    strengths: List[str] = []
    risks: List[str] = []
    checklist: List[str] = []
    is_fin = fin["is_financial"]

    dy_rk = _f(stock.get("dy_pct_rank_5y"))
    px_rk = _f(stock.get("px_pct_rank_5y"))
    no_cut = _f(stock.get("dps_no_cut_ratio_5y"))
    consec = _f(stock.get("consecutive_div_years"))
    dy_spread = _f(stock.get("dy_spread_pct"))

    if dy_rk is not None and dy_rk >= 70:
        strengths.append(f"当前归属财年股息率处于近 5 年 {dy_rk:.1f}% 高分位，相对 10Y 国债息差 {dy_spread:+.2f}%。")
    if no_cut is not None and no_cut >= 80 and consec is not None and consec >= 8:
        strengths.append(f"连续分红 {int(consec)} 年，近 5 年不降息比例 {no_cut:.0f}%，派息纪律较强。")
    if not is_fin:
        ocf_ratios = [x["ocf_to_np"] for x in fin["dupont"] if x.get("ocf_to_np") is not None]
        if len(ocf_ratios) >= 3 and all(v >= 1.0 for v in ocf_ratios):
            strengths.append(f"连续 {len(ocf_ratios)} 年净现比（OCF/归母净利）均 ≥ 1.0（最新 {ocf_ratios[-1]:.2f}x），盈利含金量扎实。")
        elif ocf_ratios and ocf_ratios[-1] < 0.8:
            risks.append(f"最新年报净现比仅 {ocf_ratios[-1]:.2f}x（<0.8），利润转化为经营现金流偏弱。")
        surplus_neg = [x["fiscal_year"] for x in fin["waterfall"] if x.get("fcf_surplus_bn") is not None and x["fcf_surplus_bn"] < 0]
        if len(surplus_neg) >= 2:
            risks.append(f"近 4 年有 {len(surplus_neg)} 年（{','.join(map(str, surplus_neg))}）FCF 小于估算分红总额，存在消耗存量现金或外部融资派息特征。")
        ar_list = [x["ar_to_rev_pct"] for x in fin["dupont"] if x.get("ar_to_rev_pct") is not None]
        if len(ar_list) >= 2 and ar_list[-1] - ar_list[0] >= 3.0:
            risks.append(f"应收账款占营收比重由 {ar_list[0]:.1f}% 抬升至 {ar_list[-1]:.1f}%，需核查下游回款周期是否拉长。")
    else:
        pb = _f(stock.get("pb"))
        roe = _f(stock.get("official_roe_pct"))
        if pb and pb > 0 and roe and roe > 0:
            implied = round(roe / pb, 1)
            strengths.append(f"金融股按 PB={pb:.2f}x、加权 ROE={roe:.1f}% 估算隐含盈利收益率约 {implied:.1f}%。")
        wf = fin["waterfall"]
        if wf and wf[-1].get("retained_capital_rate_pct") is not None and wf[-1]["retained_capital_rate_pct"] < 5.0:
            risks.append(f"最新内生资本留存率仅 {wf[-1]['retained_capital_rate_pct']:.2f}%，若资产增速偏高可能面临再融资摊薄。")

    if len(fin["dupont"]) >= 2:
        e0, e1 = fin["dupont"][0].get("equity_multiplier"), fin["dupont"][-1].get("equity_multiplier")
        m0, m1 = fin["dupont"][0].get("net_margin_pct"), fin["dupont"][-1].get("net_margin_pct")
        if e0 and e1 and m0 and m1 and (e1 - e0 >= 0.3) and (m1 <= m0):
            risks.append(f"近 {len(fin['dupont'])} 年权益乘数抬升（{e0:.2f}x -> {e1:.2f}x）但净利率未改善，警惕靠杠杆维持 ROE。")

    if ret5y.get("available"):
        if px_rk is not None and px_rk >= 75 and ret5y.get("div_share_of_total_pct") is not None and ret5y["div_share_of_total_pct"] < 35:
            risks.append(f"近 5 年总回报中股息贡献仅占 {ret5y['div_share_of_total_pct']:.0f}%，主要依赖股价/估值上涨，且当前股价处 5Y {px_rk:.1f}% 高位，需防均值回归。")
        if ret5y.get("max_dd_5y_pct") is not None and ret5y["max_dd_5y_pct"] <= -35.0:
            risks.append(f"近 5 年历史最大回撤达 {ret5y['max_dd_5y_pct']:.1f}%（{ret5y['dd_peak_date']} 至 {ret5y['dd_trough_date']}），波动显著高于稳健公用/银行红利。")

    # 压力测试失守检查
    smat = val_stress.get("stress_matrix") or []
    if smat:
        row0 = smat[0]
        c_neg20 = next((c for c in row0["cells"] if c["profit_shock_pct"] == -20), None)
        if c_neg20 and not c_neg20["below_target"]:
            strengths.append(f"压力测试下盈利下滑 20% 仍可维持 {c_neg20['implied_yield_pct']:.2f}% 股息率，高于当前目标买点。")
        elif c_neg20 and c_neg20["below_target"]:
            risks.append(f"若未来盈利下滑 20%，隐含股息率降至 {c_neg20['implied_yield_pct']:.2f}%，跌破当前目标买点。")

    # 同赛道位置
    sc_rk = next((x for x in peer.get("ranks", []) if x["field"] == "score"), None)
    if sc_rk and sc_rk["total"] >= 4:
        if sc_rk["rank"] <= max(2, sc_rk["total"] // 4):
            strengths.append(f"在同赛道「{peer['sector']}」{sc_rk['total']} 只红利股中五维总分排第 {sc_rk['rank']} 名，横向性价比靠前。")
        elif sc_rk["rank"] >= sc_rk["total"] * 0.75:
            risks.append(f"在同赛道「{peer['sector']}」{sc_rk['total']} 只红利股中五维总分排第 {sc_rk['rank']} 名，同业比较偏弱。")

    # 跟踪核查清单
    checklist.append("核对下一期年报/季报：归母净利润增速与经营现金流净额是否同步，警惕净现比跌破 0.8。")
    if any(x["is_cut"] for x in div_cycle[-5:]):
        checklist.append("近 5 年曾出现每股分红下调，需核实该股属周期弹性分红还是阶段性盈利波动。")
    if not is_fin:
        checklist.append("跟踪年度资本开支计划（CAPEX/OCF），确认大额在建工程转固或扩产周期是否挤压分红空间。")
    else:
        checklist.append("跟踪净息差走势、不良生成率与核心一级资本充足率，评估长期 30%+ 派息率能否稳定维持。")

    return {"strengths": strengths, "counter_examples": risks, "watch_checklist": checklist}


def build_deep_analysis(
    stock: Dict[str, Any],
    scored_df: pd.DataFrame,
    ann_df: pd.DataFrame,
    div_df: pd.DataFrame,
    px_fwd: pd.DataFrame,
    px_none: pd.DataFrame,
    rf_yield: float,
    note: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """汇总生成单只股票的资深研究员全维度深度透视数据包。"""
    div_cycle = _build_dividend_cycle(div_df, ann_df)
    annual_dps_map = {x["fiscal_year"]: x["dps"] for x in div_cycle}
    fin = _build_financial_tables(stock, ann_df, div_cycle)
    custom_ty = _f((note or {}).get("custom_target_yield"))
    val_stress = build_valuation_and_stress(stock, px_none, annual_dps_map, rf_yield, custom_target_yield=custom_ty)
    ret5y = compute_5y_return_and_drawdown(px_fwd, px_none, rf_annual_pct=rf_yield)
    peer = build_peer_comparison(stock, scored_df)
    brief = _build_diagnosis_brief(stock, fin, div_cycle, val_stress, ret5y, peer)

    return {
        "is_financial": fin["is_financial"],
        "has_extended_financials": fin["has_extended_cols"],
        "cashflow_waterfall": fin["waterfall"],
        "dupont_quality": fin["dupont"],
        "dupont_driver": fin["dupont_driver"],
        "dividend_cycle": div_cycle,
        "valuation_stress": val_stress,
        "return_drawdown_5y": ret5y,
        "peer_comparison": peer,
        "diagnosis_brief": brief,
    }
