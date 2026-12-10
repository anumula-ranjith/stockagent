"""Vectorized daily screener indicators. Missing history remains unavailable."""

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal

Metric = Literal[
    "sma",
    "sma_50",
    "sma_200",
    "ema_fast",
    "ema_slow",
    "rsi",
    "roc",
    "macd",
    "macd_signal",
    "macd_hist",
    "atr",
    "atr_pct",
    "adx",
    "plus_di",
    "minus_di",
    "bb_upper",
    "bb_middle",
    "bb_lower",
    "bb_pct",
    "bb_width",
    "stoch_k",
    "stoch_d",
    "williams_r",
    "obv",
    "volume_ratio",
]


class TechnicalPeriods(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    sma_period: int = Field(20, ge=2, le=200)
    rsi_period: int = Field(14, ge=2, le=100)
    atr_period: int = Field(14, ge=2, le=100)
    adx_period: int = Field(14, ge=2, le=100)
    bb_period: int = Field(20, ge=2, le=200)
    bb_std: float = Field(2, ge=0.1, le=5)
    stoch_period: int = Field(14, ge=2, le=100)
    stoch_smooth: int = Field(3, ge=1, le=20)
    roc_period: int = Field(12, ge=1, le=200)
    volume_period: int = Field(20, ge=2, le=200)


class TechnicalRule(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    metric: Metric
    operator: Literal["at_least", "at_most"] = "at_least"
    value: float = Field(ge=-1e15, le=1e15)


def catalog(q):
    groups = {
        "Trend": [
            ("sma", f"SMA ({q.sma_period})", "price"),
            ("sma_50", "SMA (50)", "price"),
            ("sma_200", "SMA (200)", "price"),
            ("ema_fast", f"EMA ({q.ema_fast})", "price"),
            ("ema_slow", f"EMA ({q.ema_slow})", "price"),
            ("adx", f"ADX ({q.adx_period})", "0–100"),
            ("plus_di", "+DI", "0–100"),
            ("minus_di", "−DI", "0–100"),
        ],
        "Momentum": [
            ("rsi", f"RSI ({q.rsi_period})", "0–100"),
            ("roc", f"ROC ({q.roc_period})", "%"),
            ("macd", f"MACD ({q.macd_fast}, {q.macd_slow})", "price"),
            ("macd_signal", f"MACD signal ({q.macd_signal})", "price"),
            ("macd_hist", "MACD histogram", "price"),
            ("stoch_k", f"Stochastic %K ({q.stoch_period})", "0–100"),
            ("stoch_d", f"Stochastic %D ({q.stoch_smooth})", "0–100"),
            ("williams_r", f"Williams %R ({q.stoch_period})", "−100–0"),
        ],
        "Volatility": [
            ("atr", f"ATR ({q.atr_period})", "price"),
            ("atr_pct", "ATR / close", "%"),
            ("bb_upper", "Bollinger upper", "price"),
            ("bb_middle", "Bollinger middle", "price"),
            ("bb_lower", "Bollinger lower", "price"),
            ("bb_pct", "Bollinger %B", "%"),
            ("bb_width", "Bollinger bandwidth", "%"),
        ],
        "Volume": [
            ("obv", "On-balance volume", "shares"),
            ("volume_ratio", f"Volume / prior {q.volume_period}-session mean", "×"),
        ],
    }
    return [
        dict(key=key, label=label, group=group, unit=unit)
        for group, rows in groups.items()
        for key, label, unit in rows
    ]


def rma(frame, period):
    """Wilder smoothing seeded with the initial period's simple average."""
    count = frame.notna().cumsum()
    seed = frame.where(count > period).mask(count.eq(period), frame.rolling(period).mean())
    return (
        seed.ewm(alpha=1 / period, adjust=False, ignore_na=True)
        .mean()
        .where(frame.rolling(period).count().ge(period))
    )


def relative_strength_index(close, period):
    delta = close.diff()
    gain = rma(delta.clip(lower=0), period)
    loss = rma(-delta.clip(upper=0), period)
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    return rsi.mask(loss.eq(0) & gain.gt(0), 100).mask(loss.eq(0) & gain.eq(0), 50)


def compute(close, high, low, volume, q):
    rsi = relative_strength_index(close, q.rsi_period)
    delta = close.diff()
    previous = close.shift()
    tr = pd.DataFrame(
        np.maximum.reduce(
            [
                (high - low).to_numpy(),
                (high - previous).abs().to_numpy(),
                (low - previous).abs().to_numpy(),
            ]
        ),
        index=close.index,
        columns=close.columns,
    )
    atr = rma(tr, q.atr_period)
    up, down = high.diff(), -low.diff()
    plus = up.where((up > down) & (up > 0), 0).where(up.notna() & down.notna())
    minus = down.where((down > up) & (down > 0), 0).where(up.notna() & down.notna())
    tr_avg = rma(tr, q.adx_period).replace(0, np.nan)
    pdi, mdi = 100 * rma(plus, q.adx_period) / tr_avg, 100 * rma(minus, q.adx_period) / tr_avg
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    dx = dx.mask((pdi + mdi).eq(0), 0)
    mid = close.rolling(q.bb_period).mean()
    dev = close.rolling(q.bb_period).std(ddof=0) * q.bb_std
    upper, lower = mid + dev, mid - dev
    hh, ll = high.rolling(q.stoch_period).max(), low.rolling(q.stoch_period).min()
    width = (hh - ll).replace(0, np.nan)
    k = 100 * (close - ll) / width
    signed = np.sign(delta) * volume
    # Explicit zero seed; do not silently bridge a missing volume observation.
    first = close.notna().cumsum().eq(1) & close.notna() & volume.notna()
    signed = signed.mask(first, 0)
    obv = signed.cumsum().where(signed.notna())
    gap = close.notna().cummax() & (close.isna() | volume.isna())
    obv = obv.where(~gap.cummax())
    values = {
        "sma": close.rolling(q.sma_period).mean(),
        "sma_50": close.rolling(50).mean(),
        "sma_200": close.rolling(200).mean(),
        "rsi": rsi,
        "roc": (close / close.shift(q.roc_period) - 1) * 100,
        "atr": atr,
        "atr_pct": 100 * atr / close,
        "adx": rma(dx, q.adx_period),
        "plus_di": pdi,
        "minus_di": mdi,
        "bb_upper": upper,
        "bb_middle": mid,
        "bb_lower": lower,
        "bb_pct": 100 * (close - lower) / (upper - lower).replace(0, np.nan),
        "bb_width": 100 * (upper - lower) / mid,
        "stoch_k": k,
        "stoch_d": k.rolling(q.stoch_smooth).mean(),
        "williams_r": -100 * (hh - close) / width,
        "obv": obv,
        "volume_ratio": volume / volume.shift().rolling(q.volume_period).mean().replace(0, np.nan),
    }
    return pd.DataFrame(
        {key: frame.iloc[-1].where(close.iloc[-1].notna()) for key, frame in values.items()}
    ).replace([np.inf, -np.inf], np.nan)
