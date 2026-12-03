"""Supplement missing Nifty fundamentals with dated NSE observations and INR FactSet data."""

import csv
import io
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from stock_agents.ingest.company_news import get
from stock_agents.ingest.provider_values import number, ratio
from stock_agents.jobs.pipeline_stages import warehouse_writer
from stock_agents.jobs.queue import sync_engine
from stock_agents.sources.factset import FactSetClient
from stock_agents.sources.nse import NSEClient
from stock_agents.storage.postgres import Base

FIELDS = {
    "price": "P_PRICE(0,INR)",
    "book": "FF_BPS(QTR,0,0,INR)",
    "sales": "FF_SALES(LTM,0,0,INR)",
    "dps": "FF_DPS(LTM,0,0,INR)",
    "eps0": "FF_EPS(QTR,0,0,INR)",
    "eps4": "FF_EPS(QTR,-4,0,INR)",
    "sales0": "FF_SALES(QTR,0,0,INR)",
    "sales4": "FF_SALES(QTR,-4,0,INR)",
    "roe": "FF_ROE(LTM,0)",
    "roa": "FF_ROA(LTM,0)",
}
ALTERNATES = (
    "nse_security_pe",
    "nse_cash_dividend_price",
    "factset_derived",
    "issuer_heg_q2fy27_price",
)
STATEMENT_METRICS = {
    "price_to_book",
    "price_to_sales",
    "eps_growth_yoy",
    "revenue_growth_yoy",
    "dividend_yield",
    "roe_ttm",
    "roa_ttm",
}


def cash_dividend(events, isin, day):
    """Trailing cash per share/unit; reject ambiguous events or changed share bases."""
    amounts = []
    seen = set()
    for event in events:
        subject = event["subject"].strip().lower()
        ex_date = datetime.strptime(event["exDate"], "%d-%b-%Y").date()
        if not day - timedelta(days=365) < ex_date <= day:
            continue
        if event["isin"] != isin or re.search(
            r"demerger|split|bonus|rights|amalgamation|sub-div", subject
        ):
            return None
        if "dividend" not in subject and "distribution" not in subject:
            continue
        if (ex_date, subject) in seen:
            return None
        seen.add((ex_date, subject))
        rupees = r"(?:rs|re)\.?\s*(\d+(?:\.\d+)?)"
        if "distribution" in subject:
            parts = re.findall(
                r"dividend\s*-\s*" + rupees + r"\s+per unit|" + rupees + r"\s+per unit as dividend",
                subject,
            )
            if len(parts) != 1:
                return None
            amounts.append(float(next(value for value in parts[0] if value)))
        else:
            match = re.fullmatch(
                r"(?:interim |final |special )?dividend\s*-\s*" + rupees + r"\s+per share", subject
            )
            if not match:
                return None
            amounts.append(float(match[1]))
    return sum(amounts) if amounts else None


def archive_rows(path):
    response = get("https://archives.nseindia.com/content/equities/" + path)
    return csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))


def recent_listing_bars(day, tickers):
    """Recover missing sessions immediately after a new listing, without crossing a corporate action."""
    from stock_agents.jobs.pipelines import market_calendar

    sessions = [d.date() for d in market_calendar().valid_days(day - timedelta(days=28), day)][-12:]
    if not sessions:
        return {"status": "ok", "written": 0}
    with sync_engine().connect() as conn:
        ids = dict(
            conn.execute(
                text("SELECT ticker,isin FROM symbology WHERE ticker=ANY(:names)"),
                {"names": list(tickers)},
            ).all()
        )
        stored = set(
            conn.execute(
                text("""SELECT DISTINCT ticker,date FROM prices_daily
            WHERE ticker=ANY(:names) AND date BETWEEN :start AND :d AND known_date<=:d AND volume>0
            AND (adj_close>0 OR (source='angel_one' AND close>0))"""),
                {"names": list(tickers), "start": sessions[0], "d": day},
            ).all()
        )
    needed = defaultdict(set)
    for row in archive_rows("EQUITY_L.csv"):
        ticker = row["SYMBOL"].strip()
        if not ids.get(ticker) or ids[ticker] != row[" ISIN NUMBER"].strip():
            continue
        first = datetime.strptime(row[" DATE OF LISTING"].strip(), "%d-%b-%Y").date()
        if first >= sessions[0]:
            for session in sessions:
                if first <= session < day and (ticker, session) not in stored:
                    needed[session].add(ticker)
    if not needed:
        return {"status": "ok", "written": 0}
    nse = NSEClient()
    bars = []
    try:
        response = nse.session.get(
            "https://www.nseindia.com/api/corporates-corporateActions",
            params={
                "index": "equities",
                "from_date": min(needed).strftime("%d-%m-%Y"),
                "to_date": day.strftime("%d-%m-%Y"),
            },
            timeout=(8, 30),
        )
        response.raise_for_status()
        actions = response.json()
        if not isinstance(actions, list):
            raise ValueError("Invalid NSE corporate actions response")
        affected = {a["symbol"] for a in actions}
        for session, symbols in needed.items():
            book = nse.bhavcopy(session)
            for ticker in sorted(symbols - affected):
                b = book.get(ticker)
                if b and b["isin"] == ids[ticker] and b["volume"] > 0 and b["low"] > 0:
                    bars.append(
                        dict(
                            ticker=ticker,
                            date=session,
                            known_date=day,
                            source="nse_bhavcopy",
                            adj_close=b["close"],
                            **{k: b[k] for k in ("open", "high", "low", "close", "volume")},
                        )
                    )
    finally:
        nse.close()
    with warehouse_writer() as conn:
        count = (
            conn.execute(
                insert(Base.metadata.tables["prices_daily"]).values(bars).on_conflict_do_nothing()
            ).rowcount
            if bars
            else 0
        )
    return {"status": "ok", "written": count}


def nse_pe(day, members):
    directory = {
        r["SYMBOL"].strip(): r[" ISIN NUMBER"].strip() for r in archive_rows("EQUITY_L.csv")
    }
    for row in archive_rows(f"peDetail/PE_{day:%d%m%y}.csv"):
        ticker = row["SYMBOL"].strip()
        value = number(row["SYMBOL P/E"])
        if members.get(ticker) and members[ticker] == directory.get(ticker) and value and value > 0:
            yield ticker, "pe_ttm", value, "nse_security_pe"


def nse_dividends(day, members, closes):
    client = NSEClient()
    try:
        response = client.session.get(
            "https://www.nseindia.com/api/corporates-corporateActions",
            params={
                "index": "equities",
                "from_date": (day - timedelta(days=364)).strftime("%d-%m-%Y"),
                "to_date": day.strftime("%d-%m-%Y"),
            },
            timeout=(8, 30),
        )
        response.raise_for_status()
        events = response.json()
    finally:
        client.close()
    if not isinstance(events, list) or not events:
        raise ValueError("Empty NSE corporate actions response")
    by_ticker = defaultdict(list)
    for event in events:
        by_ticker[event["symbol"]].append(event)
    for ticker, isin in members.items():
        value = ratio(cash_dividend(by_ticker[ticker], isin, day), closes.get(ticker))
        if value is not None:
            yield ticker, "dividend_yield", value, "nse_cash_dividend_price"


def factset_factors(day, members, targets):
    """An alternate can be refreshed daily without replacing a primary observation."""
    with sync_engine().connect() as conn:
        values = {
            (r.ticker, r.metric): r.value
            for r in conn.execute(
                text("""
            SELECT ticker,metric,value FROM fundamentals_pit WHERE effective_date=:d
              AND known_date=:d AND source='factset_formula' AND metric IN ('market_cap','pe_ttm','eps_ttm')
        """),
                {"d": day},
            )
        }
        eps = dict(
            conn.execute(
                text("""SELECT ticker,value FROM estimates_pit WHERE effective_date=:d
            AND known_date=:d AND source='factset_formula' AND metric='eps_fy1'"""),
                {"d": day},
            ).all()
        )
    for ticker in targets["peg"]:
        pe, trailing = values.get((ticker, "pe_ttm")), values.get((ticker, "eps_ttm"))
        growth = ratio(eps.get(ticker), trailing)
        if pe and pe > 0 and growth and growth > 1:
            value = pe / (100 * (growth - 1))
            if 0 < value < 1000:
                yield ticker, "peg", value, "factset_derived"

    symbols = sorted(set().union(*(targets[k] for k in STATEMENT_METRICS)))
    by_isin = {members[t]: t for t in symbols if members[t]}
    if len(by_isin) != sum(bool(members[t]) for t in symbols):
        raise ValueError("Ambiguous FactSet identity")
    isins = sorted(by_isin)
    client = FactSetClient.from_env()
    for offset in range(0, len(isins), 40):
        names, cols = client._columns(isins[offset : offset + 40], ["P_CURRENCY", *FIELDS.values()])
        for formula in ["P_CURRENCY", *FIELDS.values()]:
            if cols[formula].get("error") or len(cols[formula]["result"]) != len(names):
                raise ValueError("Invalid FactSet formula response")
        for i, isin in enumerate(names):
            if cols["P_CURRENCY"]["result"][i] != "Indian Rupee":
                continue
            ticker = by_isin[isin]
            v = {k: number(cols[f]["result"][i]) for k, f in FIELDS.items()}
            sales = v["sales"]
            ratios = {
                "price_to_book": ratio(v["price"], v["book"]),
                "price_to_sales": ratio(
                    values.get((ticker, "market_cap")), sales * 1e6 if sales else None
                ),
                "dividend_yield": ratio(v["dps"], v["price"]),
                "eps_growth_yoy": ratio(v["eps0"], v["eps4"]),
                "revenue_growth_yoy": ratio(v["sales0"], v["sales4"]),
                "roe_ttm": None if v["roe"] is None else v["roe"] / 100,
                "roa_ttm": None if v["roa"] is None else v["roa"] / 100,
            }
            for metric, value in ratios.items():
                if value is None or ticker not in targets[metric]:
                    continue
                if metric.endswith("_yoy"):
                    value -= 1
                elif metric not in ("roa_ttm", "roe_ttm") and value < 0:
                    continue
                yield ticker, metric, value, "factset_derived"


def refresh_fundamentals(day, tickers, source_status):
    table = Base.metadata.tables["fundamentals_pit"]
    params = {"d": day, "tickers": list(tickers), "alts": list(ALTERNATES)}
    primary_inputs = text("""SELECT ticker,metric FROM (
        SELECT DISTINCT ON(ticker,metric) ticker,metric,value,source FROM fundamentals_pit
        WHERE ticker=ANY(:tickers) AND effective_date<=:d AND known_date<=:d
        ORDER BY ticker,metric,effective_date DESC,known_date DESC,(source=ANY(:alts)),source
    ) latest WHERE value IS NOT NULL AND NOT (source=ANY(:alts))""")
    with sync_engine().connect() as conn:
        members = dict(
            conn.execute(
                text("SELECT ticker,isin FROM symbology WHERE ticker=ANY(:tickers)"), params
            ).all()
        )
        closes = dict(
            conn.execute(
                text("""SELECT ticker,close FROM prices_daily WHERE ticker=ANY(:tickers)
            AND date=:d AND known_date<=:d AND source='nse_bhavcopy' AND close>0 AND volume>0"""),
                params,
            ).all()
        )
        primary = set(conn.execute(primary_inputs, params).all())
        # Reprice reviewed issuer EPS only while it is the latest available EPS observation.
        issuer_eps = conn.execute(
            text("""SELECT ticker,value FROM (SELECT DISTINCT ON(ticker)
            ticker,value,source FROM fundamentals_pit WHERE ticker=ANY(:tickers) AND metric='eps_ttm'
            AND known_date<=:d AND effective_date<=:d AND value IS NOT NULL
            ORDER BY ticker,effective_date DESC,known_date DESC,source) q
            WHERE source='issuer_heg_q2fy27' AND value>0"""),
            params,
        ).all()

    targets = {
        m: {t for t in members if (t, m) not in primary}
        for m in STATEMENT_METRICS | {"peg", "pe_ttm"}
    }
    records = {}
    sources = {
        "nse_pe": nse_pe(day, members),
        "nse_dividends": nse_dividends(
            day, {t: members[t] for t in targets["dividend_yield"]}, closes
        ),
        "issuer_pe": (
            (t, "pe_ttm", closes[t] / eps, "issuer_heg_q2fy27_price")
            for t, eps in issuer_eps
            if t in closes
        ),
        "factset_alternates": factset_factors(day, members, targets),
    }
    for source, stream in sources.items():
        count = 0
        try:
            for ticker, metric, value, label in stream:
                key = ticker, metric
                if key in records or key in primary or not math.isfinite(value):
                    continue
                records[key] = dict(
                    ticker=ticker,
                    metric=metric,
                    value=value,
                    source=label,
                    fiscal_period=f"snapshot:{day}",
                    effective_date=day,
                    known_date=day,
                )
                count += 1
            source_status[source] = {"status": "ok", "observations": count}
        except Exception as exc:
            source_status[source] = {
                "status": "partial",
                "error": type(exc).__name__,
                "observations": count,
            }
    with warehouse_writer() as conn:
        # A primary import may have finished while external requests were running.
        current = set(conn.execute(primary_inputs, params).all())
        rows = [row for key, row in records.items() if key not in current]
        if rows:
            stmt = insert(table).values(rows)
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=list(table.primary_key.columns),
                    set_={"value": stmt.excluded.value},
                    where=table.c.value.is_distinct_from(stmt.excluded.value),
                )
            )
