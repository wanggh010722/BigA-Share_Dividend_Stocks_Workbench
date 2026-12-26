"""近 3~5 年含息前复权历史回测模块。

重要风险披露：
本回测以当前选定的 60 只核心池回溯历史走势，存在**幸存者偏差与名单前视偏差**，
仅用于观察历史回撤特征及对比不同筛选子池的相对表现，不得视为真实样本外收益预测。
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.data_history import sync_price_history_batch
from src.database import DividendDB
from src.fuyao_client import FuyaoClient

logger = logging.getLogger(__name__)


def calc_nav_metrics(nav: pd.Series, rf_annual: float = 0.0155) -> Dict[str, float]:
    s = nav.dropna()
    if len(s) < 20 or float(s.iloc[0]) <= 0:
        return {"总收益率%": np.nan, "年化收益率%": np.nan, "年化波动率%": np.nan, "最大回撤%": np.nan, "夏普比率": np.nan}
    total_ret = float(s.iloc[-1] / s.iloc[0] - 1.0)
    days = max(1, (pd.to_datetime(s.index[-1]) - pd.to_datetime(s.index[0])).days)
    cagr = (float(s.iloc[-1] / s.iloc[0])) ** (365.25 / days) - 1.0
    rets = s.pct_change().dropna()
    vol = float(rets.std() * np.sqrt(252.0))
    roll_max = s.cummax()
    mdd = float((s / roll_max - 1.0).min())
    sharpe = (cagr - rf_annual) / vol if vol > 1e-8 else np.nan
    return {
        "总收益率%": round(total_ret * 100.0, 2),
        "年化收益率%": round(cagr * 100.0, 2),
        "年化波动率%": round(vol * 100.0, 2),
        "最大回撤%": round(mdd * 100.0, 2),
        "夏普比率": round(float(sharpe), 2) if pd.notna(sharpe) else np.nan,
    }


def fetch_csi_dividend_index_hist(start_date: date, end_date: date) -> Tuple[pd.Series, str]:
    """优先从中证官网拉取中证红利全收益指数 H00922（含息公平对照），失败退回价格指数 000922。"""
    import akshare as ak  # type: ignore

    for sym, label in (("H00922", "中证红利全收益(H00922，含息)"), ("000922", "中证红利价格指数(000922，不含息)")):
        try:
            df = ak.stock_zh_index_hist_csindex(
                symbol=sym,
                start_date=start_date.strftime("%Y%m%d"),
                end_date=end_date.strftime("%Y%m%d"),
            )
            if df is not None and not df.empty and "收盘" in df.columns:
                df = df.copy()
                df["dt"] = pd.to_datetime(df["日期"])
                ser = pd.Series(pd.to_numeric(df["收盘"], errors="coerce").values, index=df["dt"]).dropna().sort_index()
                if len(ser) >= 60:
                    return ser, label
        except Exception as exc:
            logger.debug("中证官网基准 %s 失败: %s", sym, str(exc)[:100])
    try:
        df = ak.stock_zh_index_daily_tx(symbol="sh000922")
        if df is not None and not df.empty:
            df["dt"] = pd.to_datetime(df["date"])
            ser = pd.Series(pd.to_numeric(df["close"], errors="coerce").values, index=df["dt"]).dropna().sort_index()
            ser = ser[(ser.index.date >= start_date) & (ser.index.date <= end_date)]
            if len(ser) >= 60:
                return ser, "中证红利价格指数(sh000922，不含息)"
    except Exception as exc:
        logger.warning("拉取基准指数全部失败: %s", exc)
    return pd.Series(dtype=float), "基准指数缺失"


def run_watchlist_backtest(
    db: DividendDB,
    client: FuyaoClient,
    scored_df: pd.DataFrame,
    years: int = 4,
    rf_annual: float = 0.0155,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """执行近 N 年含息前复权回测，返回 (nav_df, summary_df)。"""
    today = date.today()
    start_dt = today - timedelta(days=int(years * 365.25))
    codes = scored_df["code"].astype(str).str.zfill(6).tolist()

    px_map = sync_price_history_batch(client, db, codes, years=years, adjust="forward", as_of=today)
    px_cols: Dict[str, pd.Series] = {}
    for code, df in px_map.items():
        if not df.empty:
            s = pd.Series(df["close_price"].values, index=pd.to_datetime(df["trade_date"])).sort_index()
            px_cols[code] = s[s.index.date >= start_dt]

    if not px_cols:
        raise RuntimeError("未能获取任何标的的前复权日 K 数据")

    panel = pd.DataFrame(px_cols).sort_index().ffill()
    # 剔除上市时间过短、覆盖期不足 80% 的个股（避免起始缺值扭曲）
    valid_cols = [c for c in panel.columns if panel[c].notna().mean() >= 0.80]
    panel = panel[valid_cols].dropna(how="all")
    rets = panel.pct_change().fillna(0.0)

    nav_all = (1.0 + rets.mean(axis=1)).cumprod()
    nav_dict: Dict[str, pd.Series] = {"V2核心池等权(含息前复权)": nav_all}

    # 高质量子池（无硬红旗 且 官方/历史均 ROE>=10%）
    clean_codes = [
        c for c in valid_cols
        if not scored_df.loc[scored_df["code"] == c].empty
        and int(scored_df.loc[scored_df["code"] == c, "red_flag_count"].iloc[0]) == 0
        and float(scored_df.loc[scored_df["code"] == c, "roe_pct"].fillna(0).iloc[0]) >= 10.0
    ]
    if len(clean_codes) >= 5:
        nav_dict["无红旗且ROE≥10%子池(含息)"] = (1.0 + rets[clean_codes].mean(axis=1)).cumprod()

    # T1 压舱石子池
    t1_codes = [
        c for c in valid_cols
        if not scored_df.loc[scored_df["code"] == c].empty
        and "T1" in str(scored_df.loc[scored_df["code"] == c, "tier"].iloc[0])
    ]
    if len(t1_codes) >= 5:
        nav_dict["T1压舱石子池(含息)"] = (1.0 + rets[t1_codes].mean(axis=1)).cumprod()

    # 基准指数
    idx_ser, idx_label = fetch_csi_dividend_index_hist(panel.index[0].date(), panel.index[-1].date())
    if not idx_ser.empty:
        aligned = idx_ser.reindex(panel.index).ffill().dropna()
        if not aligned.empty:
            nav_dict[idx_label] = aligned / float(aligned.iloc[0])

    nav_df = pd.DataFrame(nav_dict).dropna(how="all")
    summary_rows: List[Dict] = []
    for name, ser in nav_df.items():
        m = calc_nav_metrics(ser, rf_annual=rf_annual)
        m["组合/基准"] = name
        m["有效起始日"] = ser.dropna().index[0].strftime("%Y-%m-%d")
        m["有效截止日"] = ser.dropna().index[-1].strftime("%Y-%m-%d")
        m["样本数"] = len(valid_cols) if "V2核心池" in name else (len(clean_codes) if "无红旗" in name else (len(t1_codes) if "T1" in name else 1))
        summary_rows.append(m)

    summary_df = pd.DataFrame(summary_rows)[["组合/基准", "样本数", "有效起始日", "有效截止日", "总收益率%", "年化收益率%", "年化波动率%", "最大回撤%", "夏普比率"]]
    return nav_df.reset_index().rename(columns={"index": "trade_date"}), summary_df
