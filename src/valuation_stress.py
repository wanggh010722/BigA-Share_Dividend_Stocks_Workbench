"""红利估值反推、双变量压力测试、5年含息收益与回撤解剖、同赛道横截面定位。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or pd.isna(v):
            return None
        val = float(v)
        return None if (np.isnan(val) or np.isinf(val)) else val
    except (TypeError, ValueError):
        return None


def build_valuation_and_stress(
    stock: Dict[str, Any],
    px_none: pd.DataFrame,
    annual_dps_map: Dict[int, float],
    rf_yield: float,
    custom_target_yield: Optional[float] = None,
) -> Dict[str, Any]:
    price = _f(stock.get("price"))
    dps_fy = _f(stock.get("dps_fy")) or _f(stock.get("dps_ttm"))
    dy_fy = _f(stock.get("dy_fy_pct"))
    dy_3y_avg = _f(stock.get("dy_3y_avg_pct"))
    payout = _f(stock.get("payout_ratio_pct"))
    eff_target = custom_target_yield if custom_target_yield is not None else _f(stock.get("effective_target_yield_pct"))

    # 1. 目标股息率反推目标价矩阵
    targets_spec = []
    if eff_target and eff_target > 0:
        targets_spec.append(("动态/自定目标买点", eff_target))
    for y in (4.0, 4.5, 5.0, 5.5, 6.0):
        if not eff_target or abs(y - eff_target) >= 0.2:
            targets_spec.append((f"目标股息率 {y:.1f}%", y))

    # 补充 5 年历史股息率 80% / 50% 分位对应水平
    if px_none is not None and not px_none.empty and annual_dps_map:
        df = px_none.dropna(subset=["close_price"]).copy()
        df["yr"] = pd.to_datetime(df["trade_date"], errors="coerce").dt.year
        df["dps_ref"] = df["yr"].apply(lambda y: annual_dps_map.get(y - 1) or annual_dps_map.get(y))
        ser = (df["dps_ref"] / pd.to_numeric(df["close_price"], errors="coerce") * 100.0).dropna()
        ser = ser[(ser > 0) & (ser < 25)]
        if len(ser) >= 60:
            q80, q50 = round(float(ser.quantile(0.8)), 2), round(float(ser.quantile(0.5)), 2)
            targets_spec.append((f"5年股息80%分位({q80:.2f}%)", q80))
            targets_spec.append((f"5年股息中位数({q50:.2f}%)", q50))

    dps_3y_smooth = (dy_3y_avg / 100.0 * price) if (dy_3y_avg and price and price > 0) else None
    reverse_table: List[Dict[str, Any]] = []
    if price and price > 0 and dps_fy and dps_fy > 0:
        for lbl, y_pct in targets_spec:
            if y_pct <= 0:
                continue
            tp_fy = round(dps_fy / (y_pct / 100.0), 2)
            gap_fy = round((tp_fy / price - 1.0) * 100.0, 2)
            tp_3y = round(dps_3y_smooth / (y_pct / 100.0), 2) if (dps_3y_smooth and dps_3y_smooth > 0) else None
            reverse_table.append({
                "scenario": lbl, "target_yield_pct": round(y_pct, 2),
                "target_price_fy": tp_fy, "gap_to_price_pct": gap_fy,
                "target_price_3y_smooth": tp_3y,
                "status": "已达买点" if gap_fy >= 0 else f"需回调 {abs(gap_fy):.1f}%",
            })

    # 2. A 股红利税后到手股息率与静态回本年数
    after_tax = []
    if dy_fy and dy_fy > 0:
        for hold_lbl, tax in (("持股≤1个月（税20%）", 0.20), ("持股1个月~1年（税10%）", 0.10), ("持股>1年（免税0%）", 0.0)):
            net_dy = round(dy_fy * (1.0 - tax), 2)
            after_tax.append({
                "holding": hold_lbl, "tax_rate_pct": round(tax * 100, 0),
                "net_yield_pct": net_dy,
                "spread_vs_10y_pct": round(net_dy - rf_yield, 2),
                "payback_years": round(100.0 / net_dy, 1) if net_dy > 0 else None,
            })

    # 3. 3x4 双变量红利压力测试（盈利变动 × 派息率变动，基于情景假设）
    profit_shocks = (0, -10, -20, -30)
    payout_deltas = (0, -5, -10)
    stress_rows: List[Dict[str, Any]] = []
    if dy_fy and dy_fy > 0:
        base_payout = payout if (payout and payout > 10) else 50.0
        for p_delta in payout_deltas:
            new_payout = max(5.0, base_payout + p_delta)
            payout_ratio_factor = new_payout / base_payout
            cells = []
            for p_shock in profit_shocks:
                scen_dy = round(dy_fy * (1.0 + p_shock / 100.0) * payout_ratio_factor, 2)
                spread = round(scen_dy - rf_yield, 2)
                breach = bool(eff_target and scen_dy < eff_target)
                cells.append({
                    "profit_shock_pct": p_shock, "implied_yield_pct": scen_dy,
                    "spread_pct": spread, "below_target": breach,
                })
            stress_rows.append({
                "payout_label": "派息率不变" if p_delta == 0 else f"派息率 {p_delta}pct",
                "assumed_payout_pct": round(new_payout, 1),
                "cells": cells,
            })

    return {
        "effective_target_yield_pct": eff_target,
        "base_payout_assumed": round(payout, 1) if payout else None,
        "reverse_targets": reverse_table,
        "after_tax_table": after_tax,
        "stress_profit_shocks": list(profit_shocks),
        "stress_matrix": stress_rows,
        "disclaimer": "情景压力测试基于当前归属财年 DPS 与静态假设测算，不代表未来盈利或分红承诺。",
    }


def compute_5y_return_and_drawdown(
    px_fwd: pd.DataFrame,
    px_none: pd.DataFrame,
    rf_annual_pct: float = 1.55,
) -> Dict[str, Any]:
    """基于前复权（含息）与不复权（纯价）5年日K，拆解股息复利贡献与全周期最大回撤及修复周期。"""
    out: Dict[str, Any] = {
        "available": False, "start_date": "-", "end_date": "-", "trading_days": 0,
        "total_return_fwd_pct": None, "cagr_fwd_pct": None,
        "total_return_price_pct": None, "cagr_price_pct": None,
        "div_cagr_contrib_pct": None, "div_share_of_total_pct": None,
        "max_dd_5y_pct": None, "dd_peak_date": "-", "dd_trough_date": "-",
        "dd_recovery_date": "-", "dd_recovery_days": None, "dd_recovered": False,
        "vol_5y_pct": None, "sharpe_5y": None,
    }
    if px_fwd is None or px_fwd.empty or len(px_fwd) < 60:
        return out

    pf = px_fwd.dropna(subset=["close_price"]).sort_values("trade_date").tail(1260).copy()
    pf["close_price"] = pd.to_numeric(pf["close_price"], errors="coerce")
    pf = pf.dropna(subset=["close_price"])
    pf = pf[pf["close_price"] > 0].reset_index(drop=True)
    if len(pf) < 60:
        return out

    s_dt, e_dt = str(pf["trade_date"].iloc[0])[:10], str(pf["trade_date"].iloc[-1])[:10]
    days = max(1, (pd.to_datetime(e_dt) - pd.to_datetime(s_dt)).days)
    p0, p1 = float(pf["close_price"].iloc[0]), float(pf["close_price"].iloc[-1])
    tot_fwd = (p1 / p0 - 1.0) * 100.0
    cagr_fwd = ((p1 / p0) ** (365.25 / days) - 1.0) * 100.0

    rets = pf["close_price"].pct_change().dropna()
    vol_5y = float(rets.std() * np.sqrt(252.0) * 100.0) if len(rets) >= 20 else None
    sharpe = round((cagr_fwd - rf_annual_pct) / vol_5y, 2) if (vol_5y and vol_5y > 0.1) else None

    # 5年最大回撤及精确峰值日、谷底日与修复天数
    roll_max = pf["close_price"].cummax()
    dd_ser = (pf["close_price"] / roll_max - 1.0) * 100.0
    trough_idx = int(dd_ser.idxmin())
    max_dd = round(float(dd_ser.iloc[trough_idx]), 2)
    peak_val = float(roll_max.iloc[trough_idx])
    peak_candidates = pf.iloc[: trough_idx + 1]
    peak_idx = int(peak_candidates[peak_candidates["close_price"] >= peak_val - 1e-9].index[0])

    after_trough = pf.iloc[trough_idx + 1 :]
    rec_rows = after_trough[after_trough["close_price"] >= peak_val - 1e-9]
    if not rec_rows.empty:
        rec_idx = int(rec_rows.index[0])
        rec_date = str(pf["trade_date"].iloc[rec_idx])[:10]
        rec_days = int(rec_idx - trough_idx)
        recovered = True
    else:
        rec_date, rec_days, recovered = "尚未创新高", None, False

    out.update({
        "available": True, "start_date": s_dt, "end_date": e_dt, "trading_days": int(len(pf)),
        "total_return_fwd_pct": round(tot_fwd, 2), "cagr_fwd_pct": round(cagr_fwd, 2),
        "max_dd_5y_pct": max_dd,
        "dd_peak_date": str(pf["trade_date"].iloc[peak_idx])[:10],
        "dd_trough_date": str(pf["trade_date"].iloc[trough_idx])[:10],
        "dd_recovery_date": rec_date, "dd_recovery_days": rec_days, "dd_recovered": recovered,
        "vol_5y_pct": round(vol_5y, 2) if vol_5y is not None else None, "sharpe_5y": sharpe,
    })

    # 对齐不复权日 K 拆解纯股价回报 vs 股息复利贡献
    if px_none is not None and not px_none.empty:
        pn = px_none.dropna(subset=["close_price"]).sort_values("trade_date").copy()
        pn["close_price"] = pd.to_numeric(pn["close_price"], errors="coerce")
        pn = pn[(pn["trade_date"].astype(str).str[:10] >= s_dt) & (pn["trade_date"].astype(str).str[:10] <= e_dt) & (pn["close_price"] > 0)]
        if len(pn) >= 60:
            n0, n1 = float(pn["close_price"].iloc[0]), float(pn["close_price"].iloc[-1])
            tot_px = (n1 / n0 - 1.0) * 100.0
            cagr_px = ((n1 / n0) ** (365.25 / days) - 1.0) * 100.0
            div_cagr = cagr_fwd - cagr_px
            out["total_return_price_pct"] = round(tot_px, 2)
            out["cagr_price_pct"] = round(cagr_px, 2)
            out["div_cagr_contrib_pct"] = round(div_cagr, 2)
            if tot_fwd > 5.0:
                div_share = np.clip((tot_fwd - tot_px) / tot_fwd * 100.0, 0.0, 100.0)
                out["div_share_of_total_pct"] = round(float(div_share), 1)
    return out


def build_peer_comparison(stock: Dict[str, Any], scored_df: pd.DataFrame) -> Dict[str, Any]:
    """构建同赛道横截面排名、同行中位数对照及 Top8 同行明细表。"""
    sector = str(stock.get("sector") or "")
    code = str(stock.get("code") or "")
    if scored_df is None or scored_df.empty or not sector:
        return {"sector": sector, "peer_count": 0, "ranks": [], "peers": []}

    peers_df = scored_df[scored_df["sector"] == sector].copy()
    n = int(len(peers_df))
    if n == 0:
        return {"sector": sector, "peer_count": 0, "ranks": [], "peers": []}

    # (field, label, suffix, higher_is_better)
    metrics_spec = [
        ("dy_fy_pct", "财年股息率", "%", True),
        ("official_roe_pct", "官方加权ROE", "%", True),
        ("dy_pct_rank_5y", "股息5Y分位", "%", True),
        ("px_pct_rank_5y", "股价5Y分位", "%", False),
        ("fcf_3y_to_div_3y", "3年FCF/分红", "x", True),
        ("vol_1y_pct", "1年波动率", "%", False),
        ("score", "五维综合分", "", True),
    ]
    ranks = []
    for col, lbl, suf, higher_better in metrics_spec:
        if col not in peers_df.columns:
            continue
        ser = pd.to_numeric(peers_df[col], errors="coerce").dropna()
        cur_v = _f(stock.get(col))
        if cur_v is None or ser.empty:
            continue
        med = round(float(ser.median()), 2)
        rank_pos = int((ser > cur_v).sum() + 1) if higher_better else int((ser < cur_v).sum() + 1)
        ranks.append({
            "field": col, "label": lbl, "suffix": suf, "value": round(cur_v, 2),
            "median": med, "diff_vs_median": round(cur_v - med, 2),
            "rank": rank_pos, "total": int(len(ser)), "higher_better": higher_better,
        })

    sort_cols = [c for c in ("score", "dy_fy_pct") if c in peers_df.columns]
    top_df = peers_df.sort_values(by=sort_cols, ascending=[False] * len(sort_cols), na_position="last").head(8) if sort_cols else peers_df.head(8)
    if code not in set(top_df["code"].astype(str)):
        cur_row = peers_df[peers_df["code"].astype(str) == code].head(1)
        top_df = pd.concat([top_df.head(7), cur_row], ignore_index=True)

    cols = ["code", "name", "price", "dy_fy_pct", "official_roe_pct", "dy_pct_rank_5y", "px_pct_rank_5y", "pe_ttm", "pb", "fcf_3y_to_div_3y", "vol_1y_pct", "score", "action_signal"]
    peer_list = []
    for _, r in top_df.iterrows():
        item = {c: (_f(r.get(c)) if c not in ("code", "name", "action_signal") else str(r.get(c) or "")) for c in cols if c in top_df.columns}
        item["is_current"] = (item.get("code") == code)
        peer_list.append(item)

    return {"sector": sector, "peer_count": n, "ranks": ranks, "peers": peer_list}
