"""US stock-level signals on a 0–100 scale, reconstructed from dated observations."""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from math import isfinite

from stock_agents.common.snapshot_cache import SnapshotCache
from stock_agents.sources.eodhd import EODHDClient

_cache = SnapshotCache(ttl=900, max_age=3600, capacity=128)


def number(value):
    try:
        value = float(value)
        return value if isfinite(value) else None
    except (TypeError, ValueError):
        return None


def score_history(candles, sentiment, earnings):
    prices = sorted((bar["date"], price) for bar in candles
                    if (price := number(bar.get("adj_close"))) is not None and price > 0)
    closes = [price for _, price in prices]
    returns = [None if i < 21 else price / closes[i - 21] - 1 for i, price in enumerate(closes)]
    reports = sorted((r["reportDate"], actual - estimate) for r in earnings.values()
                     if r.get("reportDate") and (actual := number(r.get("epsActual"))) is not None
                     and (estimate := number(r.get("epsEstimate"))) is not None)
    report_dates = [day for day, _ in reports]
    points = []
    for i in range(max(0, len(prices) - 90), len(prices)):
        day, close = prices[i]
        technical = momentum = fundamental = None
        if i >= 62:
            window = closes[i - 62:i + 1]
            low, high = min(window), max(window)
            technical = 50 if high == low else 100 * (close - low) / (high - low)
        if i >= 273:
            past = returns[i - 252:i]
            momentum = 100 * sum((r < returns[i]) + 0.5 * (r == returns[i]) for r in past) / len(past)
        start = (date.fromisoformat(day) - timedelta(days=6)).isoformat()
        news = [r for r in sentiment if start <= r["date"] <= day and r.get("count", 0) > 0]
        count = sum(r["count"] for r in news)
        tone = 50 * (1 + sum(r["count"] * r["normalized"] for r in news) / count) if count else None
        # Use the following session so after-close earnings cannot leak into that day's score.
        stop = bisect_left(report_dates, day)
        recent = reports[max(0, stop - 4):stop]
        if len(recent) == 4 and (date.fromisoformat(day) - date.fromisoformat(recent[-1][0])).days <= 150:
            fundamental = 25 * sum((diff > 0) + 0.5 * (diff == 0) for _, diff in recent)
        for agent, score in (("technical", technical), ("momentum", momentum),
                             ("sentiment", tone), ("fundamental", fundamental)):
            points.append(dict(date=day, agent=agent, score=score, imputed=False))
    return points


def history(ticker, day):
    from stock_agents.api.us_market import bars

    def load():
        symbol = ticker + ".US"
        client = EODHDClient.from_env()
        with ThreadPoolExecutor(max_workers=3) as pool:
            candles = pool.submit(bars, ticker, day)
            news = pool.submit(client.sentiments, symbol, day - timedelta(days=180), day)
            eps = pool.submit(client._get, "/fundamentals/" + symbol, {"filter": "Earnings::History"})
            def optional(future):
                try:
                    return future.result() or {}
                except (ValueError, RuntimeError):
                    return {}
            return score_history(candles.result(), optional(news).get(symbol, []), optional(eps))
    return _cache.get((ticker, day), load)
