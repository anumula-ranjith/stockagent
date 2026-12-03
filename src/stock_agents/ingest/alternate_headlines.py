"""Look for recent attributed publisher headlines on the Nifty names still missing news."""

import re
from datetime import UTC, datetime, timedelta
from time import sleep

from sqlalchemy import text

from stock_agents.ingest.company_news import (
    IST,
    PUBLISHERS,
    get,
    matching_companies,
    normalized,
    parse_rss,
    store_items,
)
from stock_agents.ingest.free_news import FEEDS
from stock_agents.jobs.queue import sync_engine


def headline_key(title):
    title = re.sub(
        r"\s+[-–|]\s+(The Economic Times|Mint|Business Standard|Moneycontrol(?:\.com)?|Livemint)$",
        "",
        title,
        flags=re.I,
    )
    return normalized(title)


def refresh(day, pending):
    if not pending:
        return {"status": "ok", "matched": 0}
    engine = sync_engine()
    start = day - timedelta(days=6)
    with engine.connect() as conn:
        companies = [
            dict(r)
            for r in conn.execute(
                text("""SELECT symbol,aliases FROM news_companies
            WHERE symbol=ANY(:tickers) ORDER BY symbol"""),
                {"tickers": sorted(pending)},
            ).mappings()
            if r["aliases"]
        ]
        seen = {
            (source, headline_key(title), symbol)
            for source, title, symbol in conn.execute(
                text("""
            SELECT source,title,symbol FROM news_items n JOIN news_item_companies m ON n.id=m.news_item_id
            WHERE n.kind='headline' AND symbol=ANY(:tickers) AND n.published_at>=:start
        """),
                {
                    "tickers": sorted(pending),
                    "start": datetime.combine(start, datetime.min.time(), IST),
                },
            )
        }
    matched, errors = set(), {}

    def ingest_feed(payload, publishers):
        staged = set()
        with engine.begin() as conn:
            for publisher in publishers:
                items, _ = parse_rss(payload, publisher)
                for item in items:
                    stamp = item["published_at"]
                    if (
                        stamp > datetime.now(UTC)
                        or not start <= stamp.astimezone(IST).date() <= day
                    ):
                        continue
                    key = headline_key(item["title"])
                    symbols = [
                        s
                        for s in matching_companies(item["title"], companies)
                        if (publisher, key, s) not in seen and (publisher, key, s) not in staged
                    ]
                    if symbols:
                        item["symbols"] = symbols
                        store_items(conn, [item])
                        staged.update((publisher, key, s) for s in symbols)
        seen.update(staged)
        matched.update(symbol for _, _, symbol in staged)

    for label, url in FEEDS.items():
        try:
            ingest_feed(get(url).content, ["The Economic Times"])
        except Exception as exc:
            errors[label] = type(exc).__name__
    domains = " OR ".join("site:" + v[0] for v in PUBLISHERS.values())
    consecutive_errors = 0
    for offset in range(0, len(companies), 6):
        terms = [
            max(c["aliases"], key=len).replace('"', "") for c in companies[offset : offset + 6]
        ]
        query = (
            "("
            + " OR ".join('"' + t + '"' for t in terms)
            + f") ({domains}) after:{start - timedelta(days=1)} before:{day + timedelta(days=1)}"
        )
        try:
            response = get(
                "https://news.google.com/rss/search",
                {"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"},
            )
            ingest_feed(response.content, PUBLISHERS)
            consecutive_errors = 0
        except Exception as exc:
            errors[f"search_batch_{offset // 6 + 1}"] = type(exc).__name__
            consecutive_errors += 1
            if consecutive_errors >= 3:
                break
        sleep(0.55)
    return {
        "status": "partial" if errors else "ok",
        "errors": errors,
        "matched": len(matched),
        "missing_company_aliases": sorted(pending - {c["symbol"] for c in companies}),
    }
