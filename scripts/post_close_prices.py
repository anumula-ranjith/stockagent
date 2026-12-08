"""Refresh completed exchange sessions and write dated price coverage reports."""
import argparse
import csv
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars
import requests
from sqlalchemy import text

from stock_agents.common.config import load_settings
from stock_agents.ingest.adjustments import adjusted_closes
from stock_agents.ingest.daily import _upsert
from stock_agents.jobs.pipeline_stages import run_stage, warehouse_writer
from stock_agents.jobs.queue import sync_engine
from stock_agents.sources.eodhd import EODHDClient
from stock_agents.sources.nse import NSEClient

ET = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")
FIELDS = ("open", "high", "low", "close", "volume")
US_COLUMNS = ("ticker", "name", "currency", "exchange", "security_type", "source",
              "endpoint", "date", "open", "high", "low", "close", "adjusted_close", "volume")
EXCHANGES = {"NYSE", "NASDAQ", "NYSE ARCA", "NYSE MKT", "NYSE AMERICAN", "AMEX", "BATS"}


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


def positive(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError):
        return False


def valid_bar(row):
    if not all(positive(row.get(k)) for k in ("open", "high", "low", "close", "adjusted_close")):
        return False
    try:
        volume = float(row["volume"])
    except (TypeError, ValueError):
        return False
    opening, high, low, close = (float(row[k]) for k in ("open", "high", "low", "close"))
    return math.isfinite(volume) and volume >= 0 and low <= min(opening, close) <= max(opening, close) <= high


def bar_quality(row):
    """Prefer a complete traded bar, then a complete zero-volume bar, then a close only."""
    if row is None or not valid_bar(row):
        return 0
    return 2 if positive(row.get("volume")) else 1


def alpaca_bars(symbols, day, adjustment):
    """Read consolidated daily bars for exact symbols, leaving unsupported aliases unresolved."""
    start = datetime.combine(day, time.min, ET)
    end = datetime.combine(day + timedelta(days=1), time.min, ET) - timedelta(seconds=1)
    params = dict(symbols=",".join(symbols), timeframe="1Day", start=start.isoformat(),
                  # The historical SIP feed excludes the most recent 15 minutes,
                  # even after the closing bell. Leave a margin for clock skew.
                  end=min(end, datetime.now(UTC) - timedelta(minutes=20)).isoformat(), adjustment=adjustment,
                  feed="sip", limit=1000, asof="-")
    response = requests.get("https://data.alpaca.markets/v2/stocks/bars", params=params,
                            headers={"APCA-API-KEY-ID": os.environ["ALPACA_KEY_ID"],
                                     "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"]},
                            timeout=25)
    response.raise_for_status()
    return {t: b for t, seq in (response.json().get("bars") or {}).items() if t in symbols
            for b in seq if datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ET).date() == day
            and positive(b.get("c")) and positive(b.get("v"))}


def us(day):
    client = EODHDClient.from_env()
    names = {m["Code"]: m for m in client._get("/exchange-symbol-list/US")
             if re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}", m.get("Code") or "")
             and m.get("Exchange") in EXCHANGES and m.get("Currency") == "USD"
             and m.get("Type") in {"Common Stock", "ETF"}}
    bulk = client.bulk_eod("US", day)
    if not names or not any(b.get("date") == str(day) and b.get("code") in names for b in bulk):
        raise RuntimeError("US directory or dated bulk close unavailable; retry after publication")
    path = load_settings().paths.raw_dir / "us" / f"us-eod-{day}.csv"
    rows = {}
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r["ticker"] in names and r["date"] == str(day) and positive(r["close"]):
                    rows[r["ticker"]] = r

    def add(ticker, bar, source, endpoint):
        if ticker in names and bar.get("date") == str(day) and positive(bar.get("close")):
            m = names[ticker]
            record = dict(ticker=ticker, name=m["Name"], currency="USD", exchange=m["Exchange"],
                          security_type=m["Type"], source=source, endpoint=endpoint, date=str(day),
                          **{k: bar.get(k) for k in (*FIELDS, "adjusted_close")})
            previous = rows.get(ticker)
            previous_quality = bar_quality(previous)
            if source == "alpaca_sip" and previous_quality == 1 and not math.isclose(
                float(previous["close"]), float(record["close"]), rel_tol=0, abs_tol=1e-6
            ):
                # A conflicting consolidated close cannot confirm the exchange bar's missing volume.
                return
            if bar_quality(record) >= previous_quality:
                rows[ticker] = record

    for bar in bulk:
        add(bar.get("code"), bar, "eodhd", "bulk")
    gaps = sorted(t for t in names if bar_quality(rows.get(t)) < 2)
    if sum(bar_quality(rows.get(t)) == 0 for t in gaps) > len(names) // 5:
        raise RuntimeError("US bulk file appears incomplete; retry before per-symbol recovery")
    errors = []

    def individual(t):
        try:
            return t, client.eod(t+".US", day, day), None
        except (RuntimeError, ValueError) as e:
            return t, [], type(e).__name__

    with ThreadPoolExecutor(max_workers=5) as pool:
        for t, bars, error in pool.map(individual, gaps):
            if error:
                errors.append({"source": "eodhd", "ticker": t, "error": error})
            for bar in bars:
                add(t, bar, "eodhd", "individual")
    gaps = sorted(t for t in names if bar_quality(rows.get(t)) < 2)
    if os.getenv("ALPACA_KEY_ID") and os.getenv("ALPACA_SECRET_KEY"):
        # The SIP endpoint accepts dots for share classes. Do not guess renamed tickers.
        eligible = [t for t in gaps if "-" not in t]
        for i in range(0, len(eligible), 50):
            group = eligible[i:i+50]
            try:
                raw = alpaca_bars(group, day, "raw")
            except requests.RequestException as e:
                errors.append({"source": "alpaca_sip", "tickers": group, "error": type(e).__name__})
                continue
            adjusted = {}
            if raw:
                try:
                    adjusted = alpaca_bars(list(raw), day, "all")
                except requests.RequestException as e:
                    errors.append({"source": "alpaca_sip", "tickers": sorted(raw), "error": type(e).__name__})
            for t, b in raw.items():
                add(t, dict(date=str(day), open=b["o"], high=b["h"], low=b["l"],
                            close=b["c"], volume=b["v"], adjusted_close=adjusted.get(t, {}).get("c")),
                    "alpaca_sip", "daily_bars")

    def emit(stream):
        writer = csv.DictWriter(stream, fieldnames=US_COLUMNS)
        writer.writeheader()
        writer.writerows(rows[t] for t in sorted(rows))

    write_file(path, emit)
    with path.open(encoding="utf-8", newline="") as f:
        saved = list(csv.DictReader(f))
    if len(saved) != len(rows) or any(r["date"] != str(day) for r in saved):
        raise RuntimeError("US snapshot verification failed")
    no_trade = sorted(r["ticker"] for r in saved if r["volume"] and float(r["volume"]) == 0)
    invalid = [r["ticker"] for r in saved if not valid_bar(r)]
    return dict(expected=len(names), priced=len(rows), missing=sorted(names.keys()-rows.keys()),
                zero_volume=no_trade, invalid=sorted(invalid), source_errors=errors, snapshot=str(path))


def run(market, requested=None):
    settings = load_settings()
    reports = settings.paths.log_dir / "price-coverage"
    now = datetime.now(UTC)
    local = now.astimezone(IST if market == "india" else ET).date()
    prior = sorted(reports.glob(f"{market}-????-??-??.json"))
    last = date.fromisoformat(prior[-1].stem[-10:]) if prior else None
    start = requested or min(local-timedelta(days=14), last or local)
    cal = calendars.get_calendar(settings.market_calendar if market == "india" else "NYSE")
    schedule = cal.schedule(start, requested or local)
    days = [key.date() for key, close in schedule.market_close.items() if close <= now]
    if requested and requested not in days:
        raise ValueError("The requested date is not a completed exchange session")
    if not days:
        return
    if not requested:
        days = [d for d in days if last and d > last] or [days[-1]]
    for day in days:
        report = india(day) if market == "india" else us(day)
        report.update(market=market, session=str(day), checked_at=datetime.now(UTC).isoformat())
        path = reports / f"{market}-{day}.json"
        write_file(path, lambda stream: json.dump(report, stream, indent=2, allow_nan=False))
        print(f"{market} {day}: {report['priced']}/{report['expected']} priced; "
              f"{len(report['missing'])} missing, {len(report['invalid'])} invalid. {path}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("market", choices=["india", "us"])
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    load_settings()
    with sync_engine().connect() as lock:
        # Serialize the dated CSV and report as well as cross-process retries.
        key = 490123006 if args.market == "india" else 490123007
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}):
            raise SystemExit("Another post-close refresh is running for this market")
        try:
            run(args.market, args.date)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
