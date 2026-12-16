"""One-share research ledger. No portfolio or brokerage writes."""

import numpy as np
import pandas as pd

from stock_agents.api.screener import History, Screen, ema
from stock_agents.engine.strategies import StrategyConfig, crossing


def paired_signals(close: pd.DataFrame, config: StrategyConfig):
    q = config.screen
    periods = {"ema_fast", "ema_slow", "macd_fast", "macd_slow", "macd_signal"}
    if (config.signal_mode != "both_with_today" or config.top_combined is not None
            or q.model_dump(exclude=periods) != Screen().model_dump(exclude=periods)):
        raise ValueError("Backtesting requires the unfiltered Nifty 500 paired crossover strategies.")
    sign = 1 if config.direction == "buy" else -1
    trend = sign * (ema(close, q.ema_fast) - ema(close, q.ema_slow))
    macd = ema(close, q.macd_fast) - ema(close, q.macd_slow)
    spread = sign * (macd - ema(macd, q.macd_signal))
    ec, mc = crossing(trend), crossing(spread)
    matches = (ec | mc) & ec.rolling(config.ema_lookback, min_periods=1).max().eq(1)
    matches &= mc.rolling(config.macd_lookback, min_periods=1).max().eq(1)
    if config.require_above:
        matches &= trend.gt(0) & spread.gt(0)
    if config.min_histogram_pct is not None:
        matches &= (100 * spread / close.where(close.gt(0))).ge(config.min_histogram_pct)
    return matches


def validate_levels(stop_pct, target_pct):
    if not 0.01 <= stop_pct <= 99.99:
        raise ValueError("Enter a stop-loss between 0.01% and 99.99%.")
    if not 0.01 <= target_pct <= 10000:
        raise ValueError("Enter a target between 0.01% and 10,000%.")


def replay(history: History, buy: StrategyConfig, sell: StrategyConfig, *, start=None, end=None,
           stop_pct=4, target_pct=12, compare=(4, 12)):
    if buy.direction != "buy" or sell.direction != "sell":
        raise ValueError("Check the directions of the shared Buy and Sell strategies.")
    close = history.close.loc[:, history.members]
    warmup = max(max(q.screen.ema_slow, q.screen.macd_slow + q.screen.macd_signal - 1)
                 + max(q.ema_lookback, q.macd_lookback) for q in (buy, sell))
    if len(close) <= warmup or close.empty:
        raise ValueError("Insufficient trading history to calculate both crossovers.")
    earliest, latest = close.index[warmup].date(), close.index[-1].date()
    if (start and start < earliest) or (end and end > latest):
        raise ValueError(f"Choose dates between {earliest} and {latest}.")
    close = close.loc[:pd.Timestamp(end or latest)]
    dates = close.index[warmup:]
    dates = dates[dates >= pd.Timestamp(start)] if start else dates[-252:]
    if dates.empty:
        raise ValueError("No trading sessions in this range. Check the start and end dates.")
    prices = history.raw.loc[dates, history.members]
    # Indicator candles are adjusted. Restore traded units before comparing to entry.
    scale = prices / close.loc[dates].where(close.loc[dates].gt(0))

    def raw_bar(frame):
        if frame is None:
            return None
        return (frame.loc[dates, history.members] * scale).round(8)

    inputs = dict(prices=prices, buys=paired_signals(close, buy).loc[dates],
                  sells=paired_signals(close, sell).loc[dates], opening=raw_bar(history.open),
                  highs=raw_bar(history.high), lows=raw_bar(history.low))
    result = ledger(**inputs, stop_pct=stop_pct, target_pct=target_pct)
    if compare != (stop_pct, target_pct):
        baseline = ledger(**inputs, stop_pct=compare[0], target_pct=compare[1])
        result["comparison"] = {
            **baseline, "positions": len(baseline["positions"]), "closed": len(baseline["closed"])
        }
    return dict(earliest=earliest, latest=latest, start=dates[0].date(), end=dates[-1].date(),
                members=len(history.members), **result)


def ledger(prices, buys, sells, *, opening=None, highs=None, lows=None, stop_pct=4, target_pct=12):
    validate_levels(stop_pct, target_pct)
    held, marks = {}, {}
    closed, curve = [], []
    realized = 0.0

    def trade(i, day, reason=None):
        entered, cost = held[i]
        marked, price = marks[i]
        return dict(ticker=prices.columns[i], entry=entered, cost=cost, date=marked,
                    stop=stop[i], target=target[i], reason=reason,
                    price=price, days=(day - entered).days, pnl=round(price - cost, 2),
                    pct=round(100 * (price / cost - 1), 2))

    stop, target = {}, {}
    def values(frame):
        return frame.to_numpy(dtype=float) if frame is not None else np.full(prices.shape, np.nan)

    for stamp, row, buy, sell, opens, high, low in zip(
        prices.index, values(prices), buys.to_numpy(), sells.to_numpy(),
        values(opening), values(highs), values(lows), strict=True
    ):
        day = stamp.date()
        valid = np.isfinite(row) & (row > 0)
        # Entries occur at the close. Only earlier positions see this day's range.
        carried = set(held)
        for i in list(held):
            if valid[i]:
                price = float(row[i])
                reason = None
                if 0 < opens[i] <= stop[i]:
                    price, reason = float(opens[i]), "Stop-loss (gap)" if opens[i] < stop[i] else "Stop-loss"
                elif opens[i] >= target[i]:
                    price, reason = target[i], "Target"
                elif 0 < low[i] <= stop[i] or price <= stop[i]:
                    # With no intraday ordering, assume the stop was touched first.
                    price, reason = stop[i], "Stop-loss"
                elif high[i] >= target[i] or price >= target[i]:
                    price, reason = target[i], "Target"
                elif sell[i]:
                    reason = "Sell signal"
                marks[i] = (day, price)
                if reason:
                    closed.append(trade(i, day, reason))
                    realized += closed[-1]["pnl"]
                    del held[i]
        for i in np.flatnonzero(valid & buy & ~sell):
            if i not in carried:
                held[i] = marks[i] = (day, float(row[i]))
                stop[i] = round(float(row[i]) * (1 - stop_pct / 100), 8)
                target[i] = round(float(row[i]) * (1 + target_pct / 100), 8)
        floating = sum(marks[i][1] - held[i][1] for i in held)
        curve.append(dict(day=day, pnl=round(realized + floating, 2)))
    positions = [trade(i, day) for i in held]
    return dict(stop_pct=stop_pct, target_pct=target_pct,
                positions=positions[::-1], closed=closed[::-1], curve=curve,
                realized=round(realized, 2), unrealized=round(floating, 2),
                invested=round(sum(t["cost"] for t in positions), 2),
                wins=sum(t["pnl"] > 0 for t in closed))
