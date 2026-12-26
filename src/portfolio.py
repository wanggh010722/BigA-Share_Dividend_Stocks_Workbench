"""个人攒股收息持仓估值、红利税计算与复投滚雪球模拟器。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

import numpy as np
import pandas as pd


def get_a_share_dividend_tax_rate(holding_days: int) -> float:
    """
    A 股股息红利差别化个人所得税政策：
    - 持股 <= 30 天（1个月以内）：20%
    - 30 天 < 持股 <= 365 天（1个月至1年）：10%
    - 持股 > 365 天（超过1年）：暂免征收（0%）
    """
    if holding_days <= 30:
        return 0.20
    if holding_days <= 365:
        return 0.10
    return 0.0


@dataclass
class CompoundingYearResult:
    year: int
    start_shares: float
    dividend_cash: float
    reinvested_shares: float
    end_shares: float
    portfolio_value: float
    yield_on_cost_pct: float


def simulate_dividend_compounding(
    initial_capital: float,
    initial_price: float,
    dividend_yield_pct: float,
    annual_dps_growth_pct: float = 3.0,
    annual_price_growth_pct: float = 2.0,
    annual_extra_contribution: float = 0.0,
    years: int = 10,
    tax_rate: float = 0.0,
) -> pd.DataFrame:
    """
    攒股收息复利模拟器：
    每年将税后现金分红 + 年末追加定投金额按当年股价买入更多股份。
    YoC 口径：当年税后分红 / 年初已投入累计本金（不包含年末尚未参与全年分红的追加资金）。
    """
    if initial_capital <= 0 or initial_price <= 0:
        raise ValueError("初始本金和初始股价必须大于 0")

    shares = initial_capital / initial_price
    price = initial_price
    dps = initial_price * (dividend_yield_pct / 100.0)
    invested_start_of_year = initial_capital

    records: List[dict] = []
    for yr in range(1, years + 1):
        start_shares = shares
        gross_div = start_shares * dps
        net_div = gross_div * (1.0 - tax_rate)
        yoc = (net_div / invested_start_of_year) * 100.0

        price = price * (1.0 + annual_price_growth_pct / 100.0)
        reinvest_cash = net_div + annual_extra_contribution
        new_shares = reinvest_cash / price
        shares = start_shares + new_shares
        invested_end_of_year = invested_start_of_year + annual_extra_contribution

        records.append(
            {
                "年份": yr,
                "年初股数": round(start_shares, 1),
                "当年股价": round(price, 2),
                "每股分红": round(dps, 3),
                "税后分红现金": round(net_div, 2),
                "复投新增股数": round(new_shares, 1),
                "年末累计股数": round(shares, 1),
                "年末持仓市值": round(shares * price, 2),
                "累计投入本金": round(invested_end_of_year, 2),
                "成本股息率_YoC(%)": round(yoc, 2),
            }
        )
        invested_start_of_year = invested_end_of_year
        dps = dps * (1.0 + annual_dps_growth_pct / 100.0)

    return pd.DataFrame(records)


def evaluate_portfolio(holdings_df: pd.DataFrame, market_df: pd.DataFrame) -> pd.DataFrame:
    """合并持仓台账与最新行情，严格保留缺失股息率为空值（避免把缺数误读为 0%）。"""
    if holdings_df.empty:
        return pd.DataFrame()
    keep_cols = [c for c in ("code", "price", "dividend_yield_pct", "dps_ttm", "sector", "tier", "action_signal") if c in market_df.columns]
    merged = holdings_df.merge(market_df[keep_cols], on="code", how="left")
    merged["cost_basis"] = (merged["shares"] * merged["avg_cost"]).round(2)
    merged["market_value"] = (merged["shares"] * merged["price"].fillna(merged["avg_cost"])).round(2)
    merged["pnl"] = (merged["market_value"] - merged["cost_basis"]).round(2)
    merged["pnl_pct"] = np.where(
        merged["cost_basis"] > 0,
        (merged["pnl"] / merged["cost_basis"] * 100.0).round(2),
        np.nan,
    )
    if "dps_ttm" in merged.columns:
        raw_div = merged["shares"] * merged["dps_ttm"]
        fallback_div = merged["market_value"] * (merged["dividend_yield_pct"] / 100.0)
        merged["est_annual_dividend"] = raw_div.fillna(fallback_div).round(2)
    else:
        merged["est_annual_dividend"] = (
            merged["market_value"] * (merged["dividend_yield_pct"] / 100.0)
        ).round(2)
    merged["yield_on_cost_pct"] = np.where(
        (merged["cost_basis"] > 0) & merged["est_annual_dividend"].notna(),
        (merged["est_annual_dividend"] / merged["cost_basis"] * 100.0).round(2),
        np.nan,
    )
    return merged
