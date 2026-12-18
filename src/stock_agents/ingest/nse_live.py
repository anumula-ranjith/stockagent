"""Five-minute NSE stock and paper portfolio snapshots. Never place broker orders."""
import csv
import logging
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta

from stock_agents.common.config import load_settings
from stock_agents.ingest.angel_prices import MARKET_TZ, _bar
from stock_agents.ingest.nse_stocks import directory, root
from stock_agents.sources.angel_market import fetch_full_quotes

log = logging.getLogger(__name__)


def live_path():
    return root() / "nse-live.sqlite3"


def today():
    return datetime.now(MARKET_TZ).date()


def snapshots(tickers=None):
    if not live_path().exists():
        return {}
    with closing(sqlite3.connect(live_path().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='quotes'").fetchone():
            return {}
        sql = "SELECT * FROM quotes WHERE date=?"
        args = [today().isoformat()]
        if tickers is not None:
            if not tickers:
                return {}
            sql += " AND ticker IN (" + ",".join("?" for _ in tickers) + ")"
            args.extend(tickers)
        return {r["ticker"]:dict(r) for r in db.execute(sql,args)}


def refresh():
    stocks = directory()
    if not stocks:
        raise RuntimeError("NSE directory has not been loaded")
    day = today()
    by_symbol = {s["ticker"]:s for s in stocks}
    reasons = dict.fromkeys(by_symbol, "No broker quote returned")
    rows = []
    for inst, quote in fetch_full_quotes(list(by_symbol), day):
        t = inst.ticker
        if inst.symbol != t + "-" + by_symbol[t]["series"]:
            reasons[t] = "Series differs from NSE directory"
            continue
        bar = _bar(t, quote, day, day)
        if not bar:
            reasons[t] = "No valid trade today"
            continue
        rows.append((t,by_symbol[t]["isin"],str(day),bar["exchange_trade_at"].isoformat(),
                     bar["open"],bar["high"],bar["low"],bar["close"],bar["volume"]))
    with closing(sqlite3.connect(live_path(),timeout=15)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS quotes(ticker TEXT PRIMARY KEY,isin TEXT,date TEXT,
                      time TEXT,open REAL,high REAL,low REAL,close REAL,volume INTEGER)""")
        db.executemany("""INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(ticker)
            DO UPDATE SET isin=excluded.isin,date=excluded.date,time=excluded.time,open=excluded.open,
            high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume
            WHERE excluded.time>=quotes.time""",rows)
    live = snapshots()
    folder = load_settings().paths.log_dir / "price-coverage"
    folder.mkdir(parents=True,exist_ok=True)
    report = folder / f"nse-live-pending-{day}.csv"
    pending = [t for t,s in by_symbol.items() if live.get(t,{}).get("isin") != s["isin"]]
    with report.with_suffix(".tmp").open("w",newline="",encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["ticker","series","company","last_nse_trade","reason"])
        for t in pending:
            s = by_symbol[t]
            w.writerow([t,s["series"],s["company_name"],s["last_trade"],reasons[t]])
    report.with_suffix(".tmp").replace(report)
    return dict(session=str(day),members=len(stocks),received=len(rows),pending=len(pending))


def run():
    from stock_agents.jobs.pipelines import market_calendar
    stop = time.monotonic()
    while True:
        now = datetime.now(MARKET_TZ)
        try:
            sessions = market_calendar().schedule(now.date(),now.date())
            if not sessions.empty and sessions.market_open.iloc[0] <= now <= sessions.market_close.iloc[0]+timedelta(minutes=5):
                print(now.isoformat(),refresh(),flush=True)
        except Exception as exc:
            log.warning("NSE live update failed: %s",type(exc).__name__)
        stop += 300
        if stop < time.monotonic():
            stop = time.monotonic()+30
        time.sleep(max(0, stop-time.monotonic()))


if __name__ == "__main__":
    run()
