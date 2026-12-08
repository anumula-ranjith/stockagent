"""Incremental repair of traded NSE equity history for a dated Nifty 500 universe."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import cache as memoize
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import text

from stock_agents.common.config import load_settings
from stock_agents.common.price_basis import (
    CHART_CANDLE_FILTER,
    VALID_ADJUSTED_SQL,
    VALID_OHLCV_SQL,
    verified_candle_order,
)
from stock_agents.ingest.nifty_history_sources import (
    archive_for,
    archive_url,
    atomic_bytes,
    benchmark_sessions,
    bracketed_factor,
    csv_report,
    listing_dates,
    predecessor_isin,
    verified_factor,
)
from stock_agents.jobs.pipeline_stages import warehouse_writer
from stock_agents.jobs.pipelines import market_calendar
from stock_agents.jobs.queue import sync_engine
from stock_agents.sources.eodhd import EODHDAccountError, EODHDClient
from stock_agents.sources.nse import NSEClient

# Exchange listing notices for securities absent from the regular EQ directory.
LISTED = {
    "INE2OVN25015": date(2026, 5, 14),  # NSE CML74171, Bagmane Prime Office REIT units
    "INE0Y9J01020": date(2026, 11, 27),  # HEG Nov 27 NSE filing, new demerged entity
}
# NSE CML58560 withdrew permitted trading until FORCE's Feb 14, 2024 formal listing.
SUSPENSIONS = {"INE451A01017": [(date(2023, 10, 26), date(2024, 2, 14))]}


def _coverage(conn, members, start, day, known):
    raw, adjusted, exchange_sessions = defaultdict(set), defaultdict(set), set()
    for ticker, raw_dates, adjusted_dates, official_dates in conn.execute(
        text(f"""
        WITH chosen AS (
          SELECT DISTINCT ON (ticker,date) * FROM prices_daily WHERE date BETWEEN :start AND :day
            AND ticker=ANY(:members) AND known_date<=:known AND {CHART_CANDLE_FILTER} AND {VALID_OHLCV_SQL}
          ORDER BY ticker,date,{verified_candle_order(":day")}
        )
        SELECT ticker, array_agg(date), array_agg(date) FILTER (WHERE {VALID_ADJUSTED_SQL}),
          array_agg(date) FILTER (WHERE source IN ('nse_bhavcopy','nse_bhavcopy_archive'))
        FROM chosen
        GROUP BY ticker
        """),
        dict(start=start, day=day, members=list(members), known=known),
    ):
        raw[ticker] = set(raw_dates or [])
        adjusted[ticker] = set(adjusted_dates or [])
        exchange_sessions.update(official_dates or [])
    return raw, adjusted, exchange_sessions


def _expected(members, sessions, listing, raw, errors):
    expected = {}
    for ticker, (isin, _) in members.items():
        dates = raw[ticker] & sessions
        beginning = min(dates) if dates else None
        listed = listing.get(isin, LISTED.get(isin))
        if listed:
            beginning = min(beginning or listed, listed)
        elif beginning != min(sessions):
            # An observed first trade after the window opened is only a lower bound for coverage.
            errors.append(
                f"{ticker}: unverified listing date; coverage begins at first observed trade"
            )
        expected[ticker] = {
            d
            for d in sessions
            if (beginning is None or d >= beginning)
            and not any(a <= d < b for a, b in SUSPENSIONS.get(isin, ()))
        }
    return expected


def _latest_official(conn, members, day, known):
    return {
        ticker: tuple(values)
        for ticker, *values in conn.execute(
            text("""
        SELECT ticker,open,high,low,close,volume FROM prices_daily WHERE ticker=ANY(:members)
          AND date=:day AND known_date<=:known AND source='nse_bhavcopy'
        """),
            dict(members=list(members), day=day, known=known),
        )
    }


def _vendor_rows(client, cache, symbol, required, start, finish, known):
    path = cache / "eodhd" / str(known) / (hashlib.sha256(symbol.encode()).hexdigest() + ".json")
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if (
                saved["symbol"] == symbol
                and saved["start"] <= str(start)
                and saved["finish"] >= str(finish)
            ):
                rows = {date.fromisoformat(r["date"]): r for r in saved["rows"]}
                if required <= rows.keys():
                    return rows
        except (KeyError, ValueError, TypeError):
            pass
    bars = client().eod(symbol, start, finish)
    result = {date.fromisoformat(r["date"]): r for r in bars}
    if len(bars) != len(result) or any(d < start or d > finish for d in result):
        raise ValueError("Incorrect or duplicate EODHD trading dates")
    if result:
        atomic_bytes(
            path,
            json.dumps(
                dict(symbol=symbol, start=str(start), finish=str(finish), rows=bars)
            ).encode(),
        )
    return result


def _publish(candidates, known):
    """Commit verified rows together. Preserve earlier PIT raw observations before upgrading."""
    if not candidates:
        return set()
    with warehouse_writer() as conn:
        conn.execute(
            text("""CREATE TEMP TABLE repair_bars
            (LIKE prices_daily INCLUDING DEFAULTS) ON COMMIT DROP""")
        )
        conn.execute(
            text("""INSERT INTO repair_bars(ticker,date,source,open,high,low,close,volume,adj_close,known_date)
            VALUES (:ticker,:day,'nse_bhavcopy',:open,:high,:low,:close,:volume,:adjusted,:known)"""),
            [dict(x, known=known) for x in candidates],
        )
        same_raw = "(p.open,p.high,p.low,p.close,p.volume)=(r.open,r.high,r.low,r.close,r.volume)"
        conn.execute(
            text(f"""
            INSERT INTO prices_daily(ticker,date,source,open,high,low,close,volume,adj_close,known_date)
            SELECT p.ticker,p.date,'nse_bhavcopy_archive',p.open,p.high,p.low,p.close,p.volume,p.adj_close,p.known_date
            FROM prices_daily p JOIN repair_bars r USING(ticker,date,source) WHERE {same_raw}
              AND (p.adj_close IS NULL OR p.adj_close<=0) AND r.adj_close>0 AND p.known_date<r.known_date
            ON CONFLICT(ticker,date,source) DO NOTHING""")
        )
        inserted = conn.execute(
            text("""
            INSERT INTO prices_daily(ticker,date,source,open,high,low,close,volume,adj_close,known_date)
            SELECT ticker,date,source,open,high,low,close,volume,adj_close,known_date FROM repair_bars
            ON CONFLICT(ticker,date,source) DO NOTHING RETURNING ticker,date""")
        ).all()
        upgraded = conn.execute(
            text(f"""
            UPDATE prices_daily p SET adj_close=r.adj_close,known_date=r.known_date FROM repair_bars r
            WHERE (p.ticker,p.date,p.source)=(r.ticker,r.date,r.source) AND {same_raw}
              AND (p.adj_close IS NULL OR p.adj_close<=0) AND r.adj_close>0 AND p.known_date<=r.known_date
              AND (p.known_date=r.known_date OR EXISTS(SELECT 1 FROM prices_daily a
                WHERE (a.ticker,a.date)=(p.ticker,p.date) AND a.source='nse_bhavcopy_archive'
                  AND a.known_date<=p.known_date AND (a.open,a.high,a.low,a.close,a.volume)=(p.open,p.high,p.low,p.close,p.volume)))
            RETURNING p.ticker,p.date""")
        ).all()
        written = set(inserted + upgraded)
        readback = set(
            conn.execute(
                text(f"""
            SELECT p.ticker,p.date FROM prices_daily p JOIN repair_bars r USING(ticker,date,source)
            WHERE {same_raw} AND p.adj_close IS NOT DISTINCT FROM r.adj_close AND p.known_date=r.known_date""")
            ).all()
        )
        if not written <= readback:
            raise RuntimeError("NSE repair readback did not match verified inputs")
        if written:
            conn.execute(
                text("""INSERT INTO quality_log(run_id,ts,check_name,severity,passed,detail)
                VALUES (:run, CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'nifty_history_verified', 'info',true,:detail)"""),
                [
                    dict(
                        run=f"nifty-history-{known}",
                        detail=json.dumps(
                            {**r, "exchange_archive": archive_url(r["day"]), "observed": known},
                            default=str,
                        ),
                    )
                    for r in candidates
                    if (r["ticker"], r["day"]) in written
                ],
            )
    return written


def _repair(
    nse,
    client,
    cache,
    day,
    known,
    members,
    sessions,
    needed,
    latest,
    events,
    splits,
    stored,
    errors,
):
    """Download one official file per necessary session; neighboring files only for missing factors."""
    from bisect import bisect_left

    official = {}
    reasons = {}
    stock_dates = defaultdict(set)
    dates = sorted(sessions)
    actual_isins = {}
    required = defaultdict(set)
    for ticker, d in needed:
        required[d].add(ticker)
        stock_dates[ticker].add(d)

    @lru_cache(maxsize=12)
    def archive(d):
        try:
            return latest if d == day else archive_for(nse, cache, d)
        except Exception as exc:
            errors.append(f"NSE archive {d}: {type(exc).__name__}")
            return None

    @memoize
    def predecessor(ticker, isin, split):
        idx = bisect_left(dates, split)
        if idx > 0 and idx < len(dates) and dates[idx] == split:
            # Some bhavcopies (e.g. BDL) first publish the new identifier one session after the ex-date.
            for pos in range(idx, min(idx + 2, len(dates))):
                before, after = archive(dates[pos - 1]), archive(dates[pos])
                if before and after:
                    old = predecessor_isin(isin, before, after)
                    if old:
                        return old

    def load_files(requested):
        for d, tickers in sorted(requested.items()):
            bars = archive(d)
            if not bars:
                continue
            for ticker in tickers:
                isin = members[ticker][0]
                if not isin:
                    continue
                if isin not in bars and d < day:
                    for split in sorted((s for s in splits[ticker] if d <= s <= day), reverse=True):
                        isin = predecessor(ticker, isin, split) or isin
                matches = bars.get(isin, ())
                if len(matches) == 1:
                    official[ticker, d] = matches[0]
                    actual_isins[ticker, d] = isin
                elif isin in bars.no_trade:
                    reasons[ticker, d] = "Official NSE archive reports zero traded volume"

    load_files(required)
    candidates = []
    unavailable_account = False
    for ticker, gaps in sorted(stock_dates.items()):
        to_adjust = {d for d in gaps if (ticker, d) in official and d != known}
        vendor = {}
        if to_adjust:
            symbol = members[ticker][1]
            if symbol and not unavailable_account:
                try:
                    first = max(0, bisect_left(dates, min(to_adjust)) - 4)
                    last = min(len(dates) - 1, bisect_left(dates, max(to_adjust)) + 4)
                    vendor = _vendor_rows(
                        client, cache, symbol, to_adjust, dates[first], dates[last], known
                    )
                except Exception as exc:
                    unavailable_account = isinstance(exc, EODHDAccountError)
                    errors.append(f"EODHD {ticker}: {type(exc).__name__}")
        factors = {d: verified_factor(official[ticker, d], vendor.get(d)) for d in to_adjust}
        provenance = {
            d: "same-session NSE OHLV and close/last verified against EODHD"
            for d in to_adjust
            if factors[d]
        }
        # Reuse independently traded anchors only when the vendor has usable dated observations.
        missing = [d for d in to_adjust if not factors[d]]
        if missing:
            neighbors = defaultdict(set)
            for d in missing:
                idx = bisect_left(dates, d)
                for x in dates[max(0, idx - 4) : idx + 5]:
                    if (
                        x != d
                        and (x in vendor or (ticker, x) in stored)
                        and (ticker, x) not in official
                    ):
                        neighbors[x].add(ticker)
            load_files(neighbors)
            bases = {
                d: f
                for d in vendor
                if (ticker, d) in official
                and (f := verified_factor(official[ticker, d], vendor[d]))
            }
            for d in missing:
                idx = bisect_left(dates, d)
                for x in dates[max(0, idx - 4) : idx + 5]:
                    db = stored.get((ticker, x))
                    nse_bar = official.get((ticker, x))
                    if x not in bases and db and nse_bar and tuple(db[:5]) == nse_bar[:5]:
                        bases[x] = db[5] / db[3]
            for d in missing:
                idx = bisect_left(dates, d)
                nearby = {x: bases[x] for x in dates[max(0, idx - 4) : idx + 5] if x in bases}
                factors[d] = bracketed_factor(d, official[ticker, d][3], nearby, events[ticker])
                if factors[d]:
                    left, right = max(x for x in nearby if x < d), min(x for x in nearby if x > d)
                    provenance[d] = (
                        f"action-free verified NSE share-basis anchors {left} and {right}"
                    )
        for d in sorted(gaps):
            bar = official.get((ticker, d))
            if not bar:
                reasons.setdefault(
                    (ticker, d), "No unique positive-volume NSE equity bar for this ISIN"
                )
                continue
            # Adjustments are based to the observation date. Never backdate today's share basis.
            factor = 1.0 if d == known else factors.get(d)
            adjusted = round(factor * bar[3], 8) if factor else None
            if not adjusted:
                reasons[ticker, d] = (
                    "EODHD adjusted share basis unconfirmed against traded NSE bars"
                )
            o, high, low, close, volume = bar[:5]
            candidates.append(
                dict(
                    ticker=ticker,
                    day=d,
                    open=o,
                    high=high,
                    low=low,
                    close=close,
                    volume=volume,
                    adjusted=adjusted,
                    isin=actual_isins[ticker, d],
                    current_isin=members[ticker][0],
                    exchange_symbol=bar[6],
                    series=bar[7],
                    eodhd_symbol=members[ticker][1],
                    adjustment_basis="observed session final close"
                    if d == known
                    else provenance.get(d, "unavailable"),
                )
            )
    return candidates, reasons


def refresh_history(day: date, folder: Path) -> dict:
    """Repair and re-audit Nifty 500 OHLCV and adjusted closes through the exact NSE session."""
    known = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    if day > known:
        raise ValueError("Cannot backfill future market data")
    start = day - timedelta(days=1100)
    cache = load_settings().paths.raw_dir / "nse" / "nifty-history"
    nse = NSEClient()
    try:
        return _refresh(day, known, start, Path(folder), cache, nse)
    finally:
        nse.close()


def final_evidence(day, member_tickers, matched_bars, missing_tickers):
    def digest(lines):
        return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()

    return dict(
        session=str(day),
        member_tickers_sha256=digest(sorted(member_tickers)),
        matched_rows_sha256=digest(
            f"{t}|{float(matched_bars[t][0]):.8f}|{int(matched_bars[t][1])}"
            for t in sorted(matched_bars)
        ),
        matched_rows=len(matched_bars),
        missing_tickers=sorted(missing_tickers),
    )


def _refresh(day, known, start, folder, cache, nse):
    errors = []
    client = lru_cache(maxsize=1)(EODHDClient.from_env)
    with sync_engine().connect() as conn:
        members = {
            t: (i, s)
            for t, i, s in conn.execute(
                text("""
            SELECT DISTINCT m.ticker,s.isin,s.eodhd_symbol FROM index_membership m
            LEFT JOIN symbology s ON m.ticker=s.ticker WHERE m.index_code='NIFTY500'
              AND m.ticker NOT LIKE 'DUMMY%' AND m.joined_on<=:day AND m.known_on<=:day
              AND (m.left_on IS NULL OR m.left_on>:day)
            """),
                dict(day=day),
            )
        }
        if not members:
            raise ValueError("No dated Nifty 500 membership")
        missing_ids = sorted(t for t, (isin, _) in members.items() if not isin or len(isin) != 12)
        if missing_ids:
            raise ValueError("Missing Nifty 500 security identity for " + ", ".join(missing_ids))
        # Publication gate: no prior or sparsely populated file may replace today's final.
        latest = archive_for(nse, cache, day, {i for i, _ in members.values()})
        raw, adjusted, official_dates = _coverage(conn, members, start, day, known)
        last = _latest_official(conn, members, day, known)

    sessions = benchmark_sessions(client, cache, start, day, errors) | official_dates | {day}
    # Even if the index vendor drops a weekday, explicitly check for its official exchange file.
    scheduled = {stamp.date() for stamp in market_calendar().valid_days(start, day)}
    for missing_day in sorted(scheduled - sessions):
        try:
            archive_for(nse, cache, missing_day)
            sessions.add(missing_day)
        except Exception as exc:
            errors.append(f"Trading calendar unconfirmed {missing_day}: {type(exc).__name__}")
    listing = listing_dates(nse, cache, day, errors)
    expected = _expected(members, sessions, listing, raw, errors)

    def official_missing(last):
        missing = set()
        for ticker, (isin, _) in members.items():
            bars = latest.get(isin, ())
            if len(bars) != 1 or last.get(ticker) != tuple(bars[0][:5]):
                missing.add(ticker)
        return missing

    latest_missing = official_missing(last)
    needed = {(t, d) for t in members for d in expected[t] - adjusted[t]} | {
        (t, day) for t in latest_missing
    }
    events, splits = defaultdict(set), defaultdict(set)
    reasons, written = {}, set()
    if needed:
        with sync_engine().connect() as conn:
            affected = sorted({t for t, d in needed})
            for ticker, action, kind, source, value in conn.execute(
                text("""SELECT ticker,ex_date,action_type,source,value FROM corporate_actions
                WHERE ticker=ANY(:ts) AND ex_date BETWEEN :start AND :day AND known_date<=:known"""),
                dict(ts=affected, start=start, day=day, known=known),
            ):
                events[ticker].add(action)
                if kind == "split" and source in ("nse", "eodhd") and value and value > 0:
                    splits[ticker].add(action)
            history_start = max(start, min(d for _, d in needed) - timedelta(days=14))
            history_end = min(day, max(d for _, d in needed) + timedelta(days=14))
            stored = {
                (t, d): tuple(vals)
                for t, d, *vals in conn.execute(
                    text(f"""SELECT ticker,date,open,high,low,close,volume,adj_close
                FROM prices_daily WHERE ticker=ANY(:ts) AND source='nse_bhavcopy' AND date BETWEEN :start AND :end
                AND known_date<=:known AND {VALID_OHLCV_SQL} AND {VALID_ADJUSTED_SQL}"""),
                    dict(ts=affected, start=history_start, end=history_end, known=known),
                )
            }
        # HEG's NSE-filed FY25 annual report records the Oct 18 split under its former code.
        # The FY27 demerger is a separate share-basis boundary mapped to retained HEGAM.
        if members.get("HEGAM", (None,))[0] == "INE545A01024":
            splits["HEGAM"].add(date(2024, 10, 18))
            events["HEGAM"].update((date(2024, 10, 18), date(2026, 9, 7)))
        candidates, reasons = _repair(
            nse,
            client,
            cache,
            day,
            known,
            members,
            sessions,
            needed,
            latest,
            events,
            splits,
            stored,
            errors,
        )
        written = _publish(candidates, known)
        with sync_engine().connect() as conn:
            raw, adjusted, _ = _coverage(conn, members, start, day, known)
            latest_missing = official_missing(_latest_official(conn, members, day, known))

    pending, coverage = [], []
    for ticker, wanted in sorted(expected.items()):
        raw_gaps, adj_gaps = wanted - raw[ticker], wanted - adjusted[ticker]
        final_gaps = {day} if ticker in latest_missing else set()
        for d in sorted(raw_gaps | adj_gaps | final_gaps):
            if d in final_gaps and members[ticker][0] in latest.no_trade:
                reasons[ticker, d] = "Official NSE archive reports zero traded volume"
            pending.append(
                dict(
                    ticker=ticker,
                    session=str(d),
                    missing_ohlcv=d in raw_gaps,
                    missing_adjusted=d in adj_gaps,
                    missing_official_final=d in final_gaps,
                    reason=reasons.get((ticker, d), "Stored row differs from verified NSE input"),
                )
            )
        coverage.append(
            dict(
                ticker=ticker,
                first_session=str(min(wanted)) if wanted else None,
                last_session=str(max(wanted)) if wanted else None,
                expected=len(wanted),
                valid_ohlcv=len(wanted) - len(raw_gaps),
                valid_adjusted=len(wanted) - len(adj_gaps),
                raw_pending=len(raw_gaps),
                adjusted_pending=len(adj_gaps),
                final_pending=len(final_gaps),
            )
        )
    summary_path = folder / f"nifty500-history-coverage-{day}.csv"
    pending_path = folder / f"nifty500-history-pending-{day}.csv"
    csv_report(summary_path, coverage[0], coverage)
    csv_report(
        pending_path,
        (
            "ticker",
            "session",
            "missing_ohlcv",
            "missing_adjusted",
            "missing_official_final",
            "reason",
        ),
        pending,
    )
    matched = {
        t: (latest[i][0][3], latest[i][0][4])
        for t, (i, _) in members.items()
        if t not in latest_missing
    }
    return dict(
        status="partial" if pending or errors else "complete",
        session=str(day),
        known_on=str(known),
        members=len(members),
        sessions=len(sessions),
        expected_bars=sum(map(len, expected.values())),
        written=len(written),
        raw_pending=sum(r["raw_pending"] for r in coverage),
        adjusted_pending=sum(r["adjusted_pending"] for r in coverage),
        latest_official_pending=sorted(latest_missing),
        source_errors=sorted(set(errors)),
        coverage_csv=str(summary_path),
        pending_csv=str(pending_path),
        retry_needed=bool(
            errors
            or any(
                r["reason"] != "Official NSE archive reports zero traded volume" for r in pending
            )
        ),
        final_evidence=final_evidence(day, members, matched, latest_missing),
    )
