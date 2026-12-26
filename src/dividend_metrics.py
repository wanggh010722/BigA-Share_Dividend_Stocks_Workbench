"""代码规范化与双轨分红口径纯计算函数（归属财年合并主口径 + 近365天除权对照）。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

CST = timezone(timedelta(hours=8))
UNIMPLEMENTED_KEYWORDS = ("预案", "董事会", "未通过", "不分配", "不转增", "股东大会")


def strip_code(code: str) -> str:
    s = str(code).strip().upper()
    if "." in s:
        s = s.split(".", 1)[0]
    digits = re.sub(r"\D", "", s)
    return digits.zfill(6) if digits else s


def to_thscode(code: str) -> str:
    s = str(code).strip().upper()
    if re.match(r"^\d{6}\.(SH|SZ|BJ)$", s):
        return s
    c = strip_code(s)
    if c.startswith(("60", "68", "90")):
        return f"{c}.SH"
    if c.startswith(("43", "83", "87", "92")):
        return f"{c}.BJ"
    return f"{c}.SZ"


def parse_cash_div_per_share(plan_text: str) -> Optional[float]:
    if not isinstance(plan_text, str):
        return None
    text = plan_text.strip()
    if not text or any(k in text for k in ("不分配", "不派")):
        return None
    m10 = re.search(
        r"10\s*股?\s*(?:(?:送|转(?:增)?)\s*[0-9]+(?:\.[0-9]+)?\s*股?\s*)*派(?:发现金(?:红利)?)?\s*([0-9]+(?:\.[0-9]+)?)",
        text,
    )
    if m10:
        return round(float(m10.group(1)) / 10.0, 4)
    m1 = re.search(r"每\s*股\s*派(?:发现金(?:红利)?)?\s*([0-9]+(?:\.[0-9]+)?)", text)
    if m1:
        return round(float(m1.group(1)), 4)
    return None


def parse_amount_yuan(text: Any) -> Optional[float]:
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return None
    s = str(text).strip().replace(",", "")
    if not s or s in ("--", "-", "nan", "None"):
        return None
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*(亿|万)?", s)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    return val * 1e8 if unit == "亿" else (val * 1e4 if unit == "万" else val)


def parse_date_safe(val: Any) -> Optional[date]:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s or s.lower() in ("nat", "none", "nan", "--", "-"):
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def ms_to_cst_date(ts_ms: Any) -> Optional[date]:
    if ts_ms is None or pd.isna(ts_ms):
        return None
    try:
        return datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=CST).date()
    except (TypeError, ValueError, OSError):
        return None


def count_consecutive_years(years: List[int], ref_year: int) -> int:
    uniq = sorted({int(y) for y in years if y > 1990}, reverse=True)
    if not uniq or uniq[0] < ref_year - 1:
        return 0
    consec = 1
    for i in range(1, len(uniq)):
        if uniq[i - 1] - uniq[i] == 1:
            consec += 1
        else:
            break
    return consec


def compute_dual_track_dividends(
    hist_df: pd.DataFrame,
    price: Optional[float],
    as_of: Optional[date] = None,
    has_true_report_year: bool = True,
) -> Dict[str, Any]:
    """双轨分红计算：
    - 轨道1（主口径）：最近完整归属财年合并分红（例如 2025中报 + 2025三季报 + 2025年报），消除 1.5 年叠期虚高；
    - 轨道2（对照口径）：近 365 天实际除权现金分红合计。
    同时输出：近 5 年 DPS 复合增速、近 5 年不降息比例、频次变化提示。
    """
    today = as_of or date.today()
    empty = {
        "div_fy_year": None, "dps_fy": np.nan, "dy_fy_pct": np.nan,
        "dps_365d": np.nan, "dy_365d_pct": np.nan, "dps_ttm": np.nan,
        "dividend_yield_pct": np.nan, "consecutive_div_years": 0,
        "payout_ratio_pct": np.nan, "payout_fy_pct": np.nan,
        "dps_cagr_5y_pct": np.nan, "dps_no_cut_ratio_5y": np.nan,
        "div_freq_shift": "无数据", "dividend_basis": "无分红记录",
        "total_div_yuan_fy": None, "total_div_yuan_3y": None,
        "annual_dps_map": {},
    }
    if hist_df is None or hist_df.empty:
        return empty

    df = hist_df.copy()
    df["cash_div_per_share"] = pd.to_numeric(df["cash_div_per_share"], errors="coerce")
    df = df[df["cash_div_per_share"].notna() & (df["cash_div_per_share"] > 0)].copy()
    if df.empty:
        return empty

    df["_ex_date"] = df["ex_dividend_date"].apply(parse_date_safe)
    if "plan_desc" in df.columns:
        is_unimpl = df["plan_desc"].astype(str).apply(lambda s: any(k in s for k in UNIMPLEMENTED_KEYWORDS))
    else:
        is_unimpl = pd.Series(False, index=df.index)
    impl = df[(~is_unimpl) & (df["_ex_date"].isna() | (df["_ex_date"] <= today))].copy()
    if impl.empty:
        return empty

    # 轨道2：近 365 天实际除权合计（含频次变化检测）
    dated = impl[impl["_ex_date"].notna()].copy()
    cut_365 = today - timedelta(days=365)
    cut_730 = today - timedelta(days=730)
    ev_cur = dated[dated["_ex_date"] >= cut_365]
    ev_prev = dated[(dated["_ex_date"] >= cut_730) & (dated["_ex_date"] < cut_365)]
    dps_365d = float(ev_cur["cash_div_per_share"].sum()) if not ev_cur.empty else np.nan
    dy_365d = round(dps_365d / float(price) * 100.0, 2) if (pd.notna(dps_365d) and price and price > 0) else np.nan

    # 按归属年度（或除权年份）聚合
    impl["_yr"] = pd.to_numeric(impl["report_year"], errors="coerce") if "report_year" in impl.columns else np.nan
    impl = impl.dropna(subset=["_yr"]).copy()
    impl["_yr"] = impl["_yr"].astype(int)
    annual = impl.groupby("_yr", as_index=False).agg(
        dps=("cash_div_per_share", "sum"),
        cnt=("cash_div_per_share", "count"),
        # 单笔时沿用同花顺股利支付率；多笔(中报/三季报/年报)分母不同严禁直接相加，留空交由调用方按 dps_fy / eps_fy 精确计算
        payout=("payout_ratio_pct", lambda s: float(pd.to_numeric(s, errors="coerce").dropna().iloc[0]) if (len(s) == 1 and pd.to_numeric(s, errors="coerce").notna().any()) else np.nan),
        total_yuan=("total_div_yuan", lambda s: float(pd.to_numeric(s, errors="coerce").dropna().sum()) if pd.to_numeric(s, errors="coerce").notna().any() else np.nan) if "total_div_yuan" in impl.columns else ("cash_div_per_share", lambda _: np.nan),
    ).sort_values("_yr", ascending=False)

    # 识别最近完整归属财年（<= today.year - 1）；若仅有当年数据则取当年
    cand_fy = annual[annual["_yr"] <= today.year - 1]
    fy_row = cand_fy.iloc[0] if not cand_fy.empty else annual.iloc[0]
    fy_year = int(fy_row["_yr"])
    dps_fy = float(fy_row["dps"])
    payout_fy = float(fy_row["payout"]) if pd.notna(fy_row["payout"]) and fy_row["payout"] > 0 else np.nan
    dy_fy = round(dps_fy / float(price) * 100.0, 2) if (price and price > 0) else np.nan

    # 频次变化检测：对比当年与上一完整财年，或近365天与前365天
    n_cur, n_prev = int(len(ev_cur)), int(len(ev_prev))
    cur_yr_rows = annual[annual["_yr"] == today.year]
    if not cur_yr_rows.empty and has_true_report_year:
        desc_cur = " ".join(impl[impl["_yr"] == today.year].get("plan_desc", pd.Series(dtype=str)).astype(str))
        desc_fy = " ".join(impl[impl["_yr"] == fy_year].get("plan_desc", pd.Series(dtype=str)).astype(str))
        if ("中报" in desc_cur or "三季报" in desc_cur) and ("中报" not in desc_fy and "三季报" not in desc_fy):
            freq_shift = f"{today.year}新增中期分红(防叠期)"
        elif ("中报" in desc_fy) and ("中报" not in desc_cur) and today.month >= 11:
            freq_shift = f"{today.year}未见中报分红"
        elif n_cur != n_prev:
            freq_shift = f"除权频次变动({n_prev}→{n_cur}次)"
        else:
            freq_shift = "派息节奏稳定"
    elif n_cur > n_prev:
        freq_shift = f"近1年除权增多({n_prev}→{n_cur}次，警惕叠期)"
    elif n_cur < n_prev:
        freq_shift = f"近1年除权减少({n_prev}→{n_cur}次)"
    else:
        freq_shift = "派息节奏稳定"

    # 连续分红年数（回溯至所有年份）
    years_all = annual["_yr"].tolist()
    consec = count_consecutive_years(years_all, today.year)

    # 近 5 个完整归属财年 DPS 复合增速 & 不降息比例（允许 1% 四舍五入容差）
    hist_5 = annual[annual["_yr"] <= fy_year].head(6).sort_values("_yr")
    dps_cagr = np.nan
    no_cut_ratio = np.nan
    if len(hist_5) >= 2:
        vals = hist_5["dps"].tolist()
        yrs_span = int(hist_5["_yr"].iloc[-1] - hist_5["_yr"].iloc[0])
        if vals[0] > 0 and yrs_span > 0:
            dps_cagr = round(((vals[-1] / vals[0]) ** (1.0 / yrs_span) - 1.0) * 100.0, 2)
        no_cuts = sum(1 for i in range(1, len(vals)) if vals[i] >= vals[i - 1] * 0.99)
        no_cut_ratio = round(no_cuts / (len(vals) - 1) * 100.0, 1)

    total_div_fy = float(fy_row["total_yuan"]) if pd.notna(fy_row["total_yuan"]) and fy_row["total_yuan"] > 0 else None
    fy_3 = annual[annual["_yr"] <= fy_year].head(3)["total_yuan"].dropna()
    total_div_3y = float(fy_3.sum()) if not fy_3.empty and fy_3.sum() > 0 else None

    if has_true_report_year:
        basis = f"{fy_year}完整归属财年"
        main_dps, main_dy = dps_fy, dy_fy
    else:
        basis = f"{fy_year}除权年口径(无归属期)"
        main_dps, main_dy = dps_fy, dy_fy

    return {
        "div_fy_year": fy_year,
        "dps_fy": round(dps_fy, 4),
        "dy_fy_pct": dy_fy,
        "dps_365d": round(dps_365d, 4) if pd.notna(dps_365d) else np.nan,
        "dy_365d_pct": dy_365d,
        "dps_ttm": round(main_dps, 4),
        "dividend_yield_pct": main_dy,
        "consecutive_div_years": int(consec),
        "payout_ratio_pct": round(payout_fy, 2) if pd.notna(payout_fy) else np.nan,
        "payout_fy_pct": round(payout_fy, 2) if pd.notna(payout_fy) else np.nan,
        "dps_cagr_5y_pct": dps_cagr,
        "dps_no_cut_ratio_5y": no_cut_ratio,
        "div_freq_shift": freq_shift,
        "dividend_basis": basis,
        "total_div_yuan_fy": total_div_fy,
        "total_div_yuan_3y": total_div_3y,
        "annual_dps_map": {int(r["_yr"]): round(float(r["dps"]), 4) for _, r in annual.iterrows()},
    }


def compute_dps_metrics(hist_df: pd.DataFrame, price: Optional[float], as_of: Optional[date] = None) -> Dict[str, Any]:
    """向后兼容封装（默认按归属财年双轨计算）。"""
    return compute_dual_track_dividends(hist_df, price, as_of=as_of, has_true_report_year=True)
