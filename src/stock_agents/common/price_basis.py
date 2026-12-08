"""Extend an adjusted price series with raw Angel One session snapshots."""

import pandas as pd


# Use one canonical observation per session across chart and scan endpoints.
CHART_CANDLE_FILTER = """volume > 0 AND open > 0 AND high > 0 AND low > 0 AND close > 0
    AND source IN ('angel_one','eodhd','nse_bhavcopy','nse_bhavcopy_archive')"""
CHART_CANDLE_ORDER = """(source='nse_bhavcopy' AND adj_close>0 AND adj_close<'Infinity') DESC NULLS LAST,
    (source='angel_one') DESC, (adj_close>0 AND adj_close<'Infinity') DESC NULLS LAST,
    (source='eodhd') DESC, (source='nse_bhavcopy_archive') ASC, known_date DESC"""

# PostgreSQL orders NaN above positive infinity. Require finite prices, traded
# volume and a valid OHLC range for the after-close audit and its technicals.
VALID_OHLCV_SQL = """volume>0 AND low>0 AND high<'Infinity'::float8
    AND open IS NOT NULL AND close IS NOT NULL
    AND low<=open AND low<=close AND high>=open AND high>=close"""
VALID_ADJUSTED_SQL = "adj_close>0 AND adj_close<'Infinity'::float8"


def verified_candle_order(day_param: str) -> str:
    """Prefer the official target close and valid historical adjustments for the audit."""
    return f"""(date = {day_param} AND source = 'nse_bhavcopy') DESC,
        ({VALID_ADJUSTED_SQL}) DESC NULLS LAST, {CHART_CANDLE_ORDER}"""


def indicator_closes(bars: pd.DataFrame, *, chart_basis: bool = False) -> pd.Series:
    """Return comparable indicator inputs without changing the vendor's adjusted close."""
    adjusted = bars["adj_close"].astype(float)
    if chart_basis:
        adjusted = adjusted.where(adjusted.gt(0) & adjusted.lt(float("inf")))
    missing = adjusted.isna() if chart_basis else bars["source"].eq("angel_one") & adjusted.isna()
    if not missing.any():
        return adjusted
    ordered = bars.sort_values(["ticker", "date"])
    raw = ordered.close.astype(float)
    factor = adjusted.reindex(ordered.index).div(raw.where(raw.gt(0)))
    previous_factor = factor.groupby(ordered.ticker).ffill().fillna(1.0)
    return adjusted.mask(missing, raw * previous_factor)
