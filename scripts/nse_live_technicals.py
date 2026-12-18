"""Write a stock-level technical audit using each security's last traded bar."""
import argparse
import logging
import sqlite3
import time
from contextlib import closing

import pandas as pd

from stock_agents.api.screener import Screen, ema, load_history, overlay_quotes
from stock_agents.common.config import load_settings
from stock_agents.factors.screen_technical import compute
from stock_agents.ingest.nse_live import snapshots, today
from stock_agents.ingest.nse_stocks import directory, path
from stock_agents.jobs.queue import sync_engine
from stock_agents.storage.publication import current, dataset


def indicators(close, high, low, volume):
    q = Screen()
    values = compute(close, high, low, volume, q)
    fast, slow = ema(close, q.ema_fast), ema(close, q.ema_slow)
    macd = ema(close, q.macd_fast) - ema(close, q.macd_slow)
    signal = ema(macd, q.macd_signal)
    for field, frame in dict(ema_fast=fast, ema_slow=slow, macd=macd,
                             macd_signal=signal, macd_hist=macd-signal).items():
        values[field] = frame.iloc[-1]
    return values


def run():
    day = today()
    stocks = {r['ticker']:r for r in directory()}
    live = {t:q for t,q in snapshots().items() if t in stocks and stocks[t]['isin']==q['isin']
            and (stocks[t]['last_trade'] or '') < str(day)}
    if not live:
        raise RuntimeError("No intraday snapshot available")
    release = current(sync_engine())
    with dataset(release['schema_name'] if release else None):
        base = load_history()
    h, _ = overlay_quotes(base, {'trade_date': day, 'payload': {
        t:dict(q, price=q['close']) for t,q in live.items()}})
    tracked = sorted(set(h.raw.columns) & live.keys())
    frames = []
    if tracked:
        frames.append(indicators(*(f[tracked] for f in (h.close,h.high,h.low,h.volume))))
    others = sorted(stocks.keys()-set(tracked))
    with closing(sqlite3.connect(path())) as db:
        for i in range(0,len(others),200):
            batch = others[i:i+200]
            data = {}
            for t in batch:
                bars = db.execute("SELECT close,high,low,volume FROM bars WHERE isin=? ORDER BY date",
                                  (stocks[t]["isin"],)).fetchall()
                if t in live:
                    bars.append(tuple(live[t][k] for k in ("close","high","low","volume")))
                if bars:
                    data[t] = bars
            if data:
                # Align on the last observation, preserving short histories as leading NaNs.
                fields = [pd.DataFrame({t:pd.Series([b[k] for b in bars], index=range(-len(bars),0))
                                        for t,bars in data.items()}).sort_index() for k in range(4)]
                frames.append(indicators(*fields))
    values = pd.concat(frames).reindex(sorted(stocks))
    if len(values.columns)!=25 or not values.index.is_unique:
        raise ValueError("Unexpected indicator catalog or duplicate ticker")
    missing = values.isna()
    values = values.round(4)
    values.insert(0,"missing_indicators",[",".join(missing.columns[row]) for row in missing.to_numpy()])
    values.insert(0,"price",[live[t]["close"] if t in live else None for t in values.index])
    values.insert(0,"trade_time_ist",[live[t]["time"] if t in live else None for t in values.index])
    values.insert(0,"asof",[str(day) if t in live else stocks[t]["last_trade"] for t in values.index])
    folder = load_settings().paths.log_dir / "price-coverage"
    report = folder / f"nse-live-technicals-{day}.csv"
    values.to_csv(report.with_suffix(".tmp"),index_label="ticker")
    report.with_suffix(".tmp").replace(report)
    print("listings",len(stocks),"live",len(live),"complete",int((~missing.any(axis=1)).sum()),
          "complete_live",int((~missing.loc[list(live)].any(axis=1)).sum()),"missing",int(missing.sum().sum()))
    print(missing.sum().to_dict())


def watch():
    """Recompute once per completed quote pass, including after service restarts."""
    from sqlalchemy import text
    folder = load_settings().paths.log_dir / "price-coverage"
    with sync_engine().connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(490123019)")):
            return
        lock.commit()
        while True:
            lock.execute(text("SELECT 1"))
            lock.commit()
            day = today()
            trigger = folder / f"nse-live-pending-{day}.csv"
            report = folder / f"nse-live-technicals-{day}.csv"
            try:
                if trigger.exists() and (not report.exists() or trigger.stat().st_mtime_ns > report.stat().st_mtime_ns):
                    run()
            except Exception as exc:
                logging.warning("NSE technical refresh failed: %s",type(exc).__name__)
                time.sleep(45)
            time.sleep(15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true")
    if parser.parse_args().watch:
        watch()
    else:
        run()
