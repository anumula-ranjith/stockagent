"""Refresh completed exchange sessions and write dated price coverage reports."""
import argparse
import json
import math
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars
from sqlalchemy import text

from stock_agents.common.config import load_settings
from stock_agents.ingest.adjustments import adjusted_closes
from stock_agents.ingest.daily import _upsert
from stock_agents.jobs.pipeline_stages import run_stage, warehouse_writer
from stock_agents.jobs.queue import sync_engine
from stock_agents.sources.nse import NSEClient

IST = ZoneInfo("Asia/Kolkata")
FIELDS = ("open", "high", "low", "close", "volume")


def write_file(path, emit):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", newline="", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            emit(f)
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def india(day):
    client = NSEClient()
    try:
        book = client.bhavcopy(day)
    finally:
        client.close()
    with warehouse_writer() as conn:
        members = dict(conn.execute(text("""
            SELECT DISTINCT s.ticker,s.isin FROM symbology s JOIN index_membership m USING(ticker)
            WHERE s.active AND m.index_code IN ('NIFTY500','NSE_FO') AND m.joined_on<=:day
              AND m.known_on<=:known AND (m.left_on IS NULL OR m.left_on>:day)
              AND s.ticker NOT LIKE 'DUMMY%'
        """), {"day": day, "known": datetime.now(IST).date()}).all())
        if not members or not book:
            raise RuntimeError("NSE universe or final exchange file unavailable")
        rows, no_trade, invalid = [], [], []
        for ticker, isin in sorted(members.items()):
            bar = book.get(ticker)
            if bar is None:
                continue
            if not isin or bar["isin"] != isin or bar["date"] != day:
                invalid.append(ticker)
                continue
            if bar["volume"] == 0:
                no_trade.append(ticker)
                continue
            if not all(math.isfinite(bar[k]) and bar[k] > 0 for k in FIELDS):
                invalid.append(ticker)
                continue
            rows.append(dict(ticker=ticker, date=day, source="nse_bhavcopy",
                             known_date=datetime.now(IST).date(),
                             adj_close=adjusted_closes([bar], [], day)[day],
                             **{k: bar[k] for k in FIELDS}))
        # On replays preserve previously verified historical adjustments.
        existing = {r.ticker: r for r in conn.execute(text("""
            SELECT ticker,close,adj_close FROM prices_daily WHERE date=:day AND source='nse_bhavcopy'
        """), {"day": day})}
        for r in rows:
            prior = existing.get(r["ticker"])
            if prior and prior.close == r["close"] and prior.adj_close and prior.adj_close > 0:
                r["adj_close"] = prior.adj_close
        changed = _upsert(conn, "prices_daily", rows)
        saved = {r["ticker"]: r for r in conn.execute(text("""
            SELECT ticker,open,high,low,close,volume FROM prices_daily
            WHERE date=:day AND source='nse_bhavcopy'
        """), {"day": day}).mappings()}
        for row in rows:
            if any(saved[row["ticker"]][k] != row[k] for k in FIELDS):
                raise RuntimeError("Stored NSE bar differs from the final file")
    # Run after commit. Retrying a failed publish must also work on unchanged bars.
    if rows:
        run_stage("scores", day)
        run_stage("publish", day)
    return dict(expected=len(members), priced=len(rows), changed=changed,
                missing=sorted(set(members)-book.keys()), zero_volume=no_trade, invalid=invalid)


def run(market="india", requested=None):
    if market != "india":
        raise ValueError("Only NSE India is supported")
    settings = load_settings()
    reports = settings.paths.log_dir / "price-coverage"
    now = datetime.now(UTC)
    local = now.astimezone(IST).date()
    prior = sorted(reports.glob(f"{market}-????-??-??.json"))
    last = date.fromisoformat(prior[-1].stem[-10:]) if prior else None
    start = requested or min(local-timedelta(days=14), last or local)
    cal = calendars.get_calendar(settings.market_calendar)
    schedule = cal.schedule(start, requested or local)
    days = [key.date() for key, close in schedule.market_close.items() if close <= now]
    if requested and requested not in days:
        raise ValueError("The requested date is not a completed exchange session")
    if not days:
        return
    if not requested:
        days = [d for d in days if last and d > last] or [days[-1]]
    for day in days:
        report = india(day)
        report.update(market=market, session=str(day), checked_at=datetime.now(UTC).isoformat())
        path = reports / f"{market}-{day}.json"
        write_file(path, lambda stream: json.dump(report, stream, indent=2, allow_nan=False))
        print(f"{market} {day}: {report['priced']}/{report['expected']} priced; "
              f"{len(report['missing'])} missing, {len(report['invalid'])} invalid. {path}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("market", choices=["india"])
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    load_settings()
    with sync_engine().connect() as lock:
        # Serialize the dated CSV and report as well as cross-process retries.
        key = 490123006
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}):
            raise SystemExit("Another post-close refresh is running for this market")
        try:
            run(args.market, args.date)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
