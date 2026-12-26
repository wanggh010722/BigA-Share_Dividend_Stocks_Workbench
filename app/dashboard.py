"""大A攒股收息工作台 - V2 本地网页版（6 标签完整视图）。"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import plotly.express as px
import streamlit as st

from app.components import (
    render_datasource_panel,
    render_portfolio_forms,
    render_portfolio_risk_and_calendar,
)
from app.views_extra import render_backtest_section, render_index_radar, render_stock_deep_dive
from src.config_loader import PROCESSED_DATA_DIR, load_core_watchlist, load_screening_rules
from src.database import DividendDB
from src.db_cache import read_index_membership
from src.dividend_metrics import strip_code
from src.portfolio import (
    evaluate_portfolio,
    get_a_share_dividend_tax_rate,
    simulate_dividend_compounding,
)
from src.screener import DividendScreener

st.set_page_config(page_title="大A攒股收息工作台 V2", page_icon="📊", layout="wide")


@st.cache_data(ttl=60)
def load_dashboard_data():
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()
    rf_saved = db.get_meta("cn_10y_bond_yield_pct")
    if rf_saved:
        rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
        rules["benchmark"]["cn_10y_bond_yield_date"] = db.get_meta("cn_10y_bond_yield_date", "配置值")

    wl = db.read_watchlist()
    if wl.empty:
        wl = load_core_watchlist()
        db.upsert_watchlist(wl, replace_all=True)
    wl_set = set(wl["code"].astype(str).str.zfill(6))

    snaps = db.read_latest_snapshots()
    m922 = set(read_index_membership(db, "000922")["code"].astype(str).str.zfill(6))
    m269 = set(read_index_membership(db, "H30269")["code"].astype(str).str.zfill(6))
    if not snaps.empty:
        snaps["in_csi_div"] = snaps["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
        snaps["in_low_vol"] = snaps["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)

    screener = DividendScreener(rules)
    wl_merged = wl.merge(snaps.drop(columns=["name"], errors="ignore"), on="code", how="left")
    wl_merged["in_csi_div"] = wl_merged["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
    wl_merged["in_low_vol"] = wl_merged["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)
    scored_wl = screener.score_dataframe(wl_merged)

    radar_df = pd.DataFrame()
    if not snaps.empty:
        r_sn = snaps[~snaps["code"].isin(wl_set) & ((snaps["in_csi_div"] == 1) | (snaps["in_low_vol"] == 1))].copy()
        if not r_sn.empty:
            r_sn["tier"] = "双指数雷达池"
            r_sn["sector"] = r_sn["name"].apply(
                lambda n: "银行" if any(k in str(n) for k in ("银行", "农商", "城商")) else ("保险" if any(k in str(n) for k in ("保险", "人保", "平安", "太保", "人寿")) else "指数候选")
            )
            r_sn["sub_sector"] = "-"
            r_sn["target_yield_buy_pct"] = None
            radar_df = screener.score_dataframe(r_sn)

    meta = {
        "last_run_at": db.get_meta("last_run_at", "尚未拉数"),
        "last_trade_date": db.get_meta("last_trade_date", "-"),
        "last_data_source": db.get_meta("last_data_source", "离线初始状态"),
        "rf_yield": float(rules.get("benchmark", {}).get("cn_10y_bond_yield_pct", 1.5497)),
        "rf_date": rules.get("benchmark", {}).get("cn_10y_bond_yield_date", "配置值"),
    }
    return scored_wl, radar_df, db.read_portfolio(), rules, meta


def main() -> None:
    st.title("大A攒股收息工作台 V2")
    scored, radar_df, pf, rules, meta = load_dashboard_data()
    db = DividendDB()

    st.caption(
        f"行情日期：{meta['last_trade_date']} ｜ 更新时间：{meta['last_run_at']} ｜ "
        f"数据源：{meta['last_data_source']} ｜ 10Y国债基准：{meta['rf_yield']:.4f}%（{meta['rf_date']}）｜ 仅供参考，非投资建议"
    )

    with st.sidebar:
        st.header("筛选控制台")
        tier_opts = sorted(scored["tier"].dropna().unique().tolist())
        tiers = st.multiselect("梯队筛选", options=tier_opts, default=tier_opts)
        sec_opts = sorted(scored["sector"].dropna().unique().tolist())
        sectors = st.multiselect("赛道筛选", options=sec_opts, default=sec_opts)
        min_score = st.slider("最低五维综合分", 0, 100, 0)
        only_clean = st.checkbox("仅看无排雷红旗标的", value=False)
        only_hf = st.checkbox("仅看通过硬筛选标的", value=False)
        st.divider()
        render_datasource_panel()
        st.divider()
        xlsx_files = sorted(PROCESSED_DATA_DIR.glob("*.xlsx"), reverse=True)
        if xlsx_files:
            st.download_button(
                "下载最新宋体 Excel 看板", data=xlsx_files[0].read_bytes(), file_name=xlsx_files[0].name,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        if st.button("刷新本地缓存"):
            st.cache_data.clear()
            st.rerun()

    filtered = scored[scored["tier"].isin(tiers) & scored["sector"].isin(sectors)].copy()
    filtered = filtered[filtered["score"] >= min_score]
    if only_clean:
        filtered = filtered[filtered["red_flag_count"] == 0]
    if only_hf and "hard_filter_pass" in filtered.columns:
        filtered = filtered[filtered["hard_filter_pass"]]

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("筛选后标的数", f"{len(filtered)} 只")
    v_dy = filtered["dy_fy_pct"].dropna() if "dy_fy_pct" in filtered.columns else filtered["dividend_yield_pct"].dropna()
    c2.metric("平均归属财年股息率", f"{v_dy.mean():.2f}%" if not v_dy.empty else "待拉数")
    hit_cnt = int((filtered["action_signal"] == "击球区(可分批攒股)").sum())
    c3.metric("击球区标的", f"{hit_cnt} 只")
    flag_cnt = int((filtered["red_flag_count"] > 0).sum()) if "red_flag_count" in filtered.columns else 0
    c4.metric("硬红旗预警", f"{flag_cnt} 只")
    c5.metric("10Y国债基准", f"{meta['rf_yield']:.2f}%", delta=meta["rf_date"], delta_color="off")

    t1, t2, t3, t4, t5, t6 = st.tabs(
        ["核心红利标的池", "个股深度透视", "双指数动态雷达池", "个人攒股收息台账", "复投模拟与回测", "口径说明与规则"]
    )

    with t1:
        st.subheader("V2 五维打分、双轨分红与动态买点看板")
        display_map = {
            "code": "代码", "name": "简称", "tier": "梯队", "sector": "赛道",
            "price": "最新价", "dy_fy_pct": "财年股息率%", "dy_365d_pct": "365天对照%",
            "div_freq_shift": "派息节奏", "effective_target_yield_pct": "目标买点%",
            "consecutive_div_years": "连红年", "dps_cagr_5y_pct": "5年DPS增速%",
            "dps_no_cut_ratio_5y": "不降息比%", "payout_ratio_pct": "派息率%",
            "official_roe_pct": "官方ROE%", "latest_report_period": "报告期",
            "profit_yoy_pct": "利润同比%", "revenue_yoy_pct": "营收同比%",
            "fcf_3y_to_div_3y": "3年FCF/分红", "cash_to_div_years": "现金垫(年)",
            "dy_pct_rank_5y": "5年股息分位%", "pe_ttm": "PE", "pb": "PB",
            "score": "总分", "score_yield": "利差分", "score_stab": "稳定分",
            "score_fcf": "现金流分", "score_val": "分位分", "score_roe": "ROE分",
            "red_flag_penalty": "扣分", "action_signal": "操作信号",
            "red_flags": "排雷红旗", "watch_notes": "观察提示", "filter_notes": "硬筛选说明",
        }
        cols = [c for c in display_map if c in filtered.columns]
        st.dataframe(filtered[cols].rename(columns=display_map), width="stretch", height=520)

        col_l, col_r = st.columns(2)
        with col_l:
            sec_cnt = filtered.groupby("sector", as_index=False)["code"].count()
            st.plotly_chart(px.pie(sec_cnt, names="sector", values="code", title="核心池赛道分布（10出10进重塑后）"), width="stretch")
        with col_r:
            p_df = filtered.dropna(subset=["dividend_yield_pct", "score"])
            if not p_df.empty:
                st.plotly_chart(
                    px.scatter(p_df, x="dividend_yield_pct", y="score", color="sector", hover_name="name",
                               hover_data=["official_roe_pct", "fcf_3y_to_div_3y", "dy_pct_rank_5y", "red_flags"],
                               title="归属财年股息率 vs V2 五维综合分", labels={"dividend_yield_pct": "财年股息率(%)", "score": "五维分"}),
                    width="stretch",
                )

    with t2:
        render_stock_deep_dive(db, scored)

    with t3:
        render_index_radar(radar_df)

    with t4:
        st.subheader("个人攒股收息台账与组合风控")
        st.info("提示：若显示初始 5 条持仓，为模板示例数据；可通过下方按钮一键清空或导入自己的持仓 CSV。")
        if not pf.empty:
            pf_eval = evaluate_portfolio(pf, scored)
            k1, k2, k3 = st.columns(3)
            k1.metric("总投入成本", f"¥{pf_eval['cost_basis'].sum():,.0f}")
            k2.metric("当前总市值", f"¥{pf_eval['market_value'].sum():,.0f}")
            d_sum = pf_eval["est_annual_dividend"].dropna().sum()
            k3.metric("预计年收息额", f"¥{d_sum:,.0f}" if pf_eval["est_annual_dividend"].notna().any() else "待补齐")
            pf_map = {"code": "代码", "name": "简称", "shares": "持股数", "avg_cost": "均价", "price": "现价", "cost_basis": "成本", "market_value": "市值", "pnl": "浮盈亏", "pnl_pct": "收益率%", "dividend_yield_pct": "财年股息率%", "est_annual_dividend": "年收息", "yield_on_cost_pct": "YoC%", "action_signal": "操作信号"}
            st.dataframe(pf_eval[[c for c in pf_map if c in pf_eval.columns]].rename(columns=pf_map), width="stretch")
            render_portfolio_risk_and_calendar(db, pf_eval, rules)
        render_portfolio_forms(db, scored)

    with t5:
        st.subheader("股息再投资复利模拟器（按年初累计本金计算 YoC）")
        sc1, sc2, sc3, sc4 = st.columns(4)
        init_cap = sc1.number_input("初始本金（元）", min_value=10000, value=200000, step=10000)
        init_px = sc2.number_input("初始买入价（元）", min_value=1.0, value=10.0, step=0.5)
        init_dy = sc3.slider("初始股息率（%）", 2.0, 9.0, 5.0, 0.2)
        years = sc4.slider("复投年限（年）", 5, 30, 15)
        sc5, sc6, sc7, sc8 = st.columns(4)
        dps_g = sc5.slider("每股分红年增速（%）", -3.0, 10.0, 3.0, 0.5)
        px_g = sc6.slider("股价年均涨幅（%）", -3.0, 10.0, 2.0, 0.5)
        extra_yr = sc7.number_input("年末追加定投（元）", min_value=0, value=30000, step=5000)
        hold_days = sc8.selectbox("红利税档位", options=[400, 180, 20], format_func=lambda d: {400: "持股>1年(0%)", 180: "1个月~1年(10%)", 20: "1个月内(20%)"}[d])
        sim_df = simulate_dividend_compounding(init_cap, init_px, init_dy, dps_g, px_g, extra_yr, years, get_a_share_dividend_tax_rate(hold_days))
        st.plotly_chart(px.area(sim_df, x="年份", y=["累计投入本金", "年末持仓市值"], title="攒股复投：累计本金 vs 年末总市值"), width="stretch")
        st.dataframe(sim_df, width="stretch")
        st.divider()
        render_backtest_section()

    with t6:
        st.subheader("V2 口径说明、双源机制与完整规则")
        st.markdown(
            "- **双轨分红**：主口径取最近完整归属财年合并分红（例如 2025 中报 + 三季报 + 年报），彻底消除新增中期分红引发的 1.5 年叠期虚高；近 365 天实际除权合计作对照。\n"
            "- **官方 ROE 与缓存**：调用扶摇 `financials/indicators` 获取近 3 年完整年报加权 ROE 与扣非加权 ROE 并永久缓存至 `financial_annual_cache`。\n"
            "- **历史估值分位**：采用不复权近 5 年日 K 与 `t-1` 财年 DPS/EPS 计算股息率与 PE 分位，避免前复权压低早年股价导致股息率虚高。\n"
            "- **现金流排雷平滑**：非金融股按近 3 年平均 FCF/分红（>=1.0x）与货币资金安全垫（>=2 年）综合判定；金融股（含农商行/城商行/保险）不适用工业 FCF 与负债率红线。\n"
            "- **动态买点锚**：未手动覆盖时按 `10Y 国债收益率 + 赛道默认风险溢价` 动态计算目标买点。\n"
            "- **免责声明**：本工具仅供数据研究与策略复盘，不构成投资建议。"
        )
        st.json(rules, expanded=False)


if __name__ == "__main__":
    main()
