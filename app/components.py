"""Streamlit 侧边栏与台账风控组件（V2：一键拉数、集中度风控、12个月收息日历、CSV导入导出）。"""
from __future__ import annotations

import subprocess
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from src.config_loader import PROJECT_ROOT
from src.database import DividendDB
from src.dividend_metrics import parse_date_safe, strip_code
from src.fuyao_client import FuyaoClient, mask_key_status, save_local_api_key
from src.portfolio import get_a_share_dividend_tax_rate


def render_datasource_panel() -> None:
    """同花顺扶摇 API 安全配置与页面内一键更新面板（不回显明文 Key）。"""
    status = mask_key_status()
    with st.expander("同花顺官方数据源与一键更新", expanded=not status["configured"]):
        if status["configured"]:
            st.success(f"已配置 API Key（来源：{status['source']}）")
            c1, c2 = st.columns(2)
            if c1.button("测试连接", key="btn_test_fuyao"):
                try:
                    res = FuyaoClient().test_connection("600519.SH")
                    st.success(f"正常（600519 现价 {res['sample'].get('last_price')}）")
                except Exception as exc:
                    st.error(f"连接失败：{exc}")
            if c2.button("更新核心池", key="btn_run_wl"):
                _run_pipeline_in_ui("watchlist")
            if st.button("更新双指数雷达（含核心池）", key="btn_run_idx"):
                _run_pipeline_in_ui("index")
        else:
            st.warning("尚未配置 `HITHINK_FINANCE_API_KEY`，当前回退 AkShare。")
            new_key = st.text_input("输入 HITHINK_FINANCE_API_KEY", type="password", key="fuyao_key_input")
            if st.button("保存并测试连接", key="btn_save_fuyao") and new_key.strip():
                try:
                    FuyaoClient(api_key=new_key.strip()).test_connection("600519.SH")
                    save_local_api_key(new_key.strip())
                    st.success("已验证并保存至本地 `.env.local`。")
                    st.rerun()
                except Exception as exc:
                    st.error(f"验证失败：{exc}")


def _run_pipeline_in_ui(mode: str) -> None:
    script = str(PROJECT_ROOT / "scripts" / "run_pipeline.py")
    with st.spinner(f"正在运行 {mode} 数据更新流水线..."):
        proc = subprocess.run(
            [sys.executable, script, "--mode", mode, "--source", "auto"],
            cwd=str(PROJECT_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    if proc.returncode == 0:
        st.cache_data.clear()
        st.success(f"{mode} 更新完成，正在刷新看板。")
        st.rerun()
    else:
        st.error(f"更新失败（退出码 {proc.returncode}）：\n{proc.stderr[-600:]}")


def render_portfolio_risk_and_calendar(db: DividendDB, pf_eval: pd.DataFrame, rules: dict) -> None:
    """组合 30%/15% 集中度风控预警、年收息目标进度条与未来12个月预期分红日历。"""
    limits = rules.get("portfolio_limits", {})
    max_sec = float(limits.get("max_sector_weight_pct", 30.0))
    max_stk = float(limits.get("max_single_stock_weight_pct", 15.0))
    goal_div = float(limits.get("annual_dividend_goal_yuan", 50000.0))

    total_mv = float(pf_eval["market_value"].sum())
    est_div = float(pf_eval["est_annual_dividend"].dropna().sum())
    if goal_div > 0:
        pct = min(est_div / goal_div, 1.0)
        st.progress(pct, text=f"年度收息目标进度：¥{est_div:,.0f} / ¥{goal_div:,.0f}（{est_div / goal_div * 100:.1f}%）")

    if total_mv > 0:
        pf_w = pf_eval.copy()
        pf_w["weight_pct"] = pf_w["market_value"] / total_mv * 100.0
        over_stk = pf_w[pf_w["weight_pct"] > max_stk]
        sec_w = pf_w.groupby("sector", as_index=False)["weight_pct"].sum()
        over_sec = sec_w[sec_w["weight_pct"] > max_sec]
        if not over_stk.empty:
            msg = "；".join(f"{r['name']}({r['weight_pct']:.1f}%)" for _, r in over_stk.iterrows())
            st.warning(f"单标的超 {max_stk:.0f}% 集中度红线：{msg}")
        if not over_sec.empty:
            msg = "；".join(f"{r['sector']}({r['weight_pct']:.1f}%)" for _, r in over_sec.iterrows())
            st.warning(f"单行业超 {max_sec:.0f}% 集中度红线：{msg}")
        if over_stk.empty and over_sec.empty:
            st.success(f"当前组合行业与个股权重均在风控线以内（行业<={max_sec:.0f}%，个股<={max_stk:.0f}%）。")

        c1, c2 = st.columns(2)
        with c1:
            st.plotly_chart(px.pie(sec_w, names="sector", values="weight_pct", title="持仓行业权重分布(%)"), width="stretch")
        with c2:
            # 基于近 1 年历史除权月份映射未来 12 个月预期到账日历
            cal_rows = []
            for _, h in pf_eval.iterrows():
                hd = db.read_dividend_history(h["code"])
                if hd.empty:
                    continue
                hd = hd.copy()
                hd["_dt"] = hd["ex_dividend_date"].apply(parse_date_safe)
                hd = hd.dropna(subset=["_dt"]).sort_values("_dt", ascending=False)
                latest_yr = hd["_dt"].iloc[0].year
                recent = hd[hd["_dt"].apply(lambda d: d.year == latest_yr)]
                if recent.empty:
                    continue
                for _, er in recent.iterrows():
                    amt = float(h["shares"]) * float(er["cash_div_per_share"] or 0.0)
                    if amt > 0:
                        cal_rows.append({"月份": f"{er['_dt'].month:02d}月", "标的": h["name"], "预计税前分红(元)": round(amt, 2)})
            if cal_rows:
                cal_df = pd.DataFrame(cal_rows)
                all_m = pd.DataFrame({"月份": [f"{m:02d}月" for m in range(1, 13)]})
                agg_m = all_m.merge(cal_df.groupby("月份", as_index=False)["预计税前分红(元)"].sum(), on="月份", how="left").fillna(0)
                st.plotly_chart(px.bar(agg_m, x="月份", y="预计税前分红(元)", title="预期月度分红到账日历（按最近派息月份估算）"), width="stretch")
            else:
                st.info("暂无足够历史除权日期生成分红日历。")


def render_portfolio_forms(db: DividendDB, scored: pd.DataFrame) -> None:
    """持仓增改删、一键清空示例、CSV 导入导出及真实分红现金流记录。"""
    tb1, tb2, tb3 = st.columns([1, 1, 2])
    pf = db.read_portfolio()
    if not pf.empty:
        tb1.download_button(
            "导出持仓 CSV", data=pf.to_csv(index=False).encode("utf-8-sig"),
            file_name="my_dividend_portfolio.csv", mime="text/csv",
        )
    if tb2.button("清空当前持仓（含示例）", key="btn_clear_pf"):
        db.clear_portfolio()
        st.cache_data.clear()
        st.rerun()
    uploaded = tb3.file_uploader("导入持仓 CSV（列：code,name,shares,avg_cost,first_buy_date,notes）", type=["csv"], key="pf_upload")
    if uploaded is not None:
        try:
            imp_df = pd.read_csv(uploaded, dtype={"code": str})
            imp_df["code"] = imp_df["code"].apply(strip_code)
            n = db.upsert_portfolio_from_df(imp_df)
            st.cache_data.clear()
            st.success(f"成功导入/更新 {n} 条持仓")
            st.rerun()
        except Exception as exc:
            st.error(f"导入失败：{exc}")

    c_left, c_right = st.columns(2)
    with c_left:
        with st.expander("新增或更新持仓标的"):
            with st.form("form_holding"):
                code_in = st.text_input("股票代码（6位）", placeholder="600900")
                name_in = st.text_input("股票简称", placeholder="长江电力")
                shares_in = st.number_input("持股数量（股）", min_value=0.0, value=1000.0, step=100.0)
                cost_in = st.number_input("摊薄成本价（元）", min_value=0.0, value=25.0, step=0.1)
                buy_dt = st.date_input("首次买入日期", value=date.today())
                note_in = st.text_input("备注", value="")
                if st.form_submit_button("保存持仓"):
                    pure = strip_code(code_in)
                    if len(pure) == 6 and pure.isdigit():
                        m = scored[scored["code"] == pure]
                        nm = name_in.strip() or (m.iloc[0]["name"] if not m.empty else pure)
                        db.upsert_portfolio_from_df(pd.DataFrame([{"code": pure, "name": nm, "shares": shares_in, "avg_cost": cost_in, "first_buy_date": str(buy_dt), "notes": note_in}]))
                        st.cache_data.clear()
                        st.rerun()
                    else:
                        st.error("请输入有效的 6 位股票代码")

    with c_right:
        with st.expander("登记分红到账与复投记录"):
            with st.form("form_cashflow"):
                cf_code = st.text_input("分红股票代码（6位）", placeholder="600900")
                cf_date = st.date_input("派息到账日期", value=date.today())
                cf_shares = st.number_input("登记日持股数", min_value=0.0, value=1000.0, step=100.0)
                cf_dps = st.number_input("每股现金分红（元，税前）", min_value=0.0, value=0.5, step=0.01, format="%.4f")
                hold_days = st.selectbox("持股期限", options=[400, 180, 20], format_func=lambda d: {400: "持股>1年(0%)", 180: "1个月~1年(10%)", 20: "1个月内(20%)"}[d])
                cf_reinv = st.number_input("股息复投新增股数", min_value=0.0, value=0.0, step=10.0)
                cf_note = st.text_input("备注", value="", key="cf_note")
                if st.form_submit_button("记录分红现金流"):
                    pure = strip_code(cf_code)
                    if len(pure) == 6 and pure.isdigit():
                        m = scored[scored["code"] == pure]
                        nm = m.iloc[0]["name"] if not m.empty else pure
                        db.add_dividend_cashflow(pure, nm, str(cf_date), cf_shares, cf_dps, get_a_share_dividend_tax_rate(hold_days), cf_reinv, cf_note)
                        st.cache_data.clear()
                        st.rerun()
                    else:
                        st.error("请输入有效的 6 位股票代码")

    st.markdown("#### 历史分红现金流台账")
    cfs = db.read_dividend_cashflows()
    if cfs.empty:
        st.info("暂无分红到账记录。")
    else:
        st.metric("累计税后实收分红", f"¥{cfs['net_cash_received'].sum():,.2f}")
        st.dataframe(cfs.rename(columns={"id": "编号", "code": "代码", "name": "简称", "pay_date": "派息日", "shares_held": "持股数", "div_per_share": "每股分红(元)", "tax_rate": "红利税率", "net_cash_received": "税后实收(元)", "reinvested_shares": "复投股数", "notes": "备注"}), width="stretch")
        del_id = st.selectbox("删除流水编号", options=cfs["id"].tolist(), key="sel_del_cf")
        if st.button("删除选中流水", key="btn_del_cf"):
            db.delete_dividend_cashflow(int(del_id))
            st.cache_data.clear()
            st.rerun()
