"""个股深度透视、双指数雷达池与历史回测视图组件。"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.config_loader import PROCESSED_DATA_DIR
from src.data_history import compute_5y_valuation_percentiles
from src.database import DividendDB
from src.db_cache import read_financial_annual, read_price_history


def render_stock_deep_dive(db: DividendDB, scored: pd.DataFrame) -> None:
    st.subheader("个股深度透视（5年通道 / 4年现金流 / 五维拆解 / 分红历史）")
    options = [f"{r['code']} {r['name']}" for _, r in scored.iterrows()]
    if not options:
        st.info("暂无标的。")
        return
    selected = st.selectbox("选择标的", options, key="deep_dive_sel")
    sel_code = selected.split()[0]
    info = scored[scored["code"] == sel_code].iloc[0]

    st.markdown(
        f"**赛道**：{info['sector']} / {info.get('sub_sector', '-')} ｜ **梯队**：{info['tier']} ｜ "
        f"**动态/目标买点**：{info.get('effective_target_yield_pct', '-')}%（{info.get('target_yield_source', '-')}） ｜ "
        f"**派息节奏**：{info.get('div_freq_shift', '-')}  \n"
        f"**核心收息逻辑**：{info.get('business_moat', '-')}  \n"
        f"**重点盯防风险**：{info.get('key_risk_to_watch', '-')}"
    )

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("财年股息率", f"{info.get('dy_fy_pct', float('nan')):.2f}%" if pd.notna(info.get("dy_fy_pct")) else "-")
    k2.metric("近365天对照", f"{info.get('dy_365d_pct', float('nan')):.2f}%" if pd.notna(info.get("dy_365d_pct")) else "-")
    k3.metric("官方加权ROE", f"{info.get('official_roe_pct', float('nan')):.2f}%" if pd.notna(info.get("official_roe_pct")) else "-")
    k4.metric("5年股息率分位", f"{info.get('dy_pct_rank_5y', float('nan')):.1f}%" if pd.notna(info.get("dy_pct_rank_5y")) else "-")
    k5.metric("现金垫(年)", f"{info.get('cash_to_div_years', float('nan')):.2f}年" if pd.notna(info.get("cash_to_div_years")) else "金融不适用")

    # 五维得分拆解条形图 + 历史现金流对比图
    c_l, c_r = st.columns(2)
    with c_l:
        dim_df = pd.DataFrame([
            {"维度": "股息利差(30%)", "得分": float(info.get("score_yield", 0))},
            {"维度": "连红稳定(25%)", "得分": float(info.get("score_stab", 0))},
            {"维度": "现金流覆盖(20%)", "得分": float(info.get("score_fcf", 0))},
            {"维度": "估值分位(15%)", "得分": float(info.get("score_val", 0))},
            {"维度": "ROE质量(10%)", "得分": float(info.get("score_roe", 0))},
        ])
        fig_dim = px.bar(dim_df, x="得分", y="维度", orientation="h", range_x=[0, 100], title=f"五维得分拆解（总分 {info.get('score')}，扣分 {info.get('red_flag_penalty', 0)}）")
        st.plotly_chart(fig_dim, width="stretch")

    with c_r:
        ann_df = read_financial_annual(db, sel_code)
        if not ann_df.empty:
            a_plot = ann_df.sort_values("fiscal_year").tail(4).copy()
            for col in ("operating_income", "parent_net_profit", "ocf", "capex", "fcf"):
                a_plot[col] = pd.to_numeric(a_plot[col], errors="coerce") / 1e8
            fig_cf = go.Figure()
            for col, lbl in (("parent_net_profit", "归母净利(亿)"), ("ocf", "经营现金流(亿)"), ("capex", "资本开支(亿)"), ("fcf", "自由现金流(亿)")):
                fig_cf.add_trace(go.Bar(name=lbl, x=a_plot["fiscal_year"].astype(str), y=a_plot[col]))
            fig_cf.update_layout(barmode="group", title="近4年归母净利润与现金流结构（亿元）")
            st.plotly_chart(fig_cf, width="stretch")
        else:
            st.info("暂无缓存的多年年报数据。")

    # 近 5 年不复权股价 & 历史股息率通道图
    px_none = read_price_history(db, sel_code, adjust="none")
    hist = db.read_dividend_history(sel_code)
    if not px_none.empty and not hist.empty:
        h_tmp = hist.copy()
        h_tmp["_yr"] = pd.to_numeric(h_tmp["report_year"], errors="coerce")
        dps_map = h_tmp.dropna(subset=["_yr"]).groupby("_yr")["cash_div_per_share"].sum().to_dict()
        dps_map = {int(k): float(v) for k, v in dps_map.items()}
        eps_map = {int(r["fiscal_year"]): float(r["basic_eps"]) for _, r in ann_df.iterrows() if pd.notna(r.get("basic_eps"))} if not ann_df.empty else {}
        _, _, ser_df = compute_5y_valuation_percentiles(px_none, dps_map, eps_map, info.get("dy_fy_pct"), info.get("pe_ttm"))
        if not ser_df.empty:
            fig_ch = go.Figure()
            fig_ch.add_trace(go.Scatter(x=ser_df["trade_date"], y=ser_df["close_price"], name="不复权收盘价(元)", yaxis="y1"))
            fig_ch.add_trace(go.Scatter(x=ser_df["trade_date"], y=ser_df["hist_dy"], name="历史参考股息率(%)", yaxis="y2", line=dict(dash="dot")))
            fig_ch.update_layout(
                title=f"{selected} 近5年不复权股价 vs 历史参考股息率",
                yaxis=dict(title="股价(元)"),
                yaxis2=dict(title="股息率(%)", overlaying="y", side="right"),
                legend=dict(orientation="h"),
            )
            st.plotly_chart(fig_ch, width="stretch")

    if hist.empty:
        st.warning("本地数仓暂无该股历史分红记录。")
    else:
        annual = hist.groupby("report_year", as_index=False)["cash_div_per_share"].sum().sort_values("report_year")
        st.plotly_chart(px.bar(annual, x="report_year", y="cash_div_per_share", title=f"{selected} 历年每股现金分红（归属年度，元/股）"), width="stretch")
        st.dataframe(hist, width="stretch")


def render_index_radar(radar_df: pd.DataFrame) -> None:
    st.subheader("双指数动态雷达池（中证红利 000922 与 红利低波 H30269 未入核心池候选）")
    if radar_df.empty:
        st.info("当前尚未扫描双指数雷达候选股，请在侧边栏点击「更新双指数雷达（含核心池）」或运行 `python scripts/run_pipeline.py --mode index`。")
        return
    only_both = st.checkbox("仅看双指数同时入选（000922 ∩ H30269）", value=False, key="radar_both")
    show = radar_df.copy()
    if only_both:
        show = show[(show["in_csi_div"] == 1) & (show["in_low_vol"] == 1)]
    r_map = {
        "code": "代码", "name": "简称", "in_csi_div": "中证红利", "in_low_vol": "红利低波",
        "price": "最新价", "dy_fy_pct": "财年股息率%", "dy_365d_pct": "365天股息率%",
        "div_freq_shift": "派息节奏", "consecutive_div_years": "连红年数",
        "payout_ratio_pct": "派息率%", "roe_pct": "ROE%", "profit_yoy_pct": "利润同比%",
        "pe_ttm": "PE(TTM)", "pb": "PB", "score": "五维分", "red_flags": "排雷红旗",
    }
    st.caption(f"雷达候选总数：{len(show)} 只（用于定期复盘调池，默认不自动加入核心池）")
    st.dataframe(show[[c for c in r_map if c in show.columns]].rename(columns=r_map), width="stretch", height=520)


def render_backtest_section() -> None:
    st.subheader("近 4 年含息前复权历史回测对照")
    nav_path = PROCESSED_DATA_DIR / "backtest_nav.csv"
    sum_path = PROCESSED_DATA_DIR / "backtest_summary.csv"
    if not nav_path.exists() or not sum_path.exists():
        st.info("尚未运行历史回测，可执行 `python scripts/run_backtest.py` 生成。")
        return
    st.warning("方法论提示：本回测以当前选定的 60 只核心名单回溯历史，存在幸存者偏差与名单前视偏差，仅用于观察历史波动回撤与相对风格差异，不得视为真实样本外收益预测。")
    sum_df = pd.read_csv(sum_path)
    nav_df = pd.read_csv(nav_path)
    st.dataframe(sum_df, width="stretch")
    value_cols = [c for c in nav_df.columns if c != "trade_date"]
    st.plotly_chart(px.line(nav_df, x="trade_date", y=value_cols, title="累计净值曲线（起始日=1.00，前复权含息口径）"), width="stretch")
