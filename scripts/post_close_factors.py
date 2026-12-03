"""Refresh post-close Nifty factor inputs, verify rankings and export the exact missing tickers."""

import argparse
import csv
import json
import math
from datetime import UTC, date, datetime, timedelta

import pandas as pd
from sqlalchemy import text

from scripts.post_close_prices import write_file
from stock_agents.common.config import load_settings
from stock_agents.engine.ranker import (
    AGENTS,
    FUND,
    MOM,
    SENT,
    TECH,
    RankSettings,
    feature,
    score_book,
)
from stock_agents.engine.ranker_inputs import snapshot_inputs
from stock_agents.ingest import alternate_headlines
from stock_agents.ingest.alternate_factors import recent_listing_bars, refresh_fundamentals
from stock_agents.ingest.nse_insider import refresh_insider_filings
from stock_agents.ingest.nse_short_selling import refresh_short_selling
from stock_agents.jobs.pipeline_stages import run_stage
from stock_agents.jobs.pipelines import TZ, market_calendar
from stock_agents.jobs.queue import sync_engine
from stock_agents.storage.warehouse import connect

GROUPS = {"Technical": TECH, "Sentiment": SENT, "Momentum": MOM, "Fundamental": FUND}


def snapshot(day):
    with connect(read_only=True) as conn:
        return snapshot_inputs(conn, day)


def try_source(statuses, name, fn):
    try:
        result = fn()
        statuses[name] = {
            key: value
            for key, value in result.items()
            if key not in ("sources", "failures", "errors")
        }
        statuses[name].setdefault("status", "ok")
        if result.get("failures") or result.get("errors"):
            statuses[name].update(
                status="partial", errors_count=len(result.get("failures") or result["errors"])
            )
        print(name, statuses[name]["status"], flush=True)
    except Exception as exc:
        # HTTP exceptions can contain authenticated URLs.
        statuses[name] = {"status": "failed", "error": type(exc).__name__}
        print(name, "failed", type(exc).__name__, flush=True)


def check_scores(day, raw):
    frame, _ = score_book(raw, RankSettings())
    with connect(read_only=True) as conn:
        saved = conn.execute(
            """SELECT ticker,agent,score,passes FROM agent_scores
                WHERE date=? AND ticker=ANY(?) AND agent=ANY(?)""",
            [day, raw.index.tolist(), list(AGENTS)],
        ).all()
        official = set(
            conn.execute(
                """SELECT DISTINCT ticker FROM prices_daily WHERE date=? AND
                known_date<=? AND ticker=ANY(?) AND source='nse_bhavcopy' AND close>0 AND adj_close>0 AND volume>0""",
                [day, day, raw.index.tolist()],
            ).scalars()
        )
    if len(saved) != len(raw) * len(AGENTS):
        raise RuntimeError("Stored ranking rows missing")
    for ticker, agent, stored, observed in saved:
        expected = frame.at[ticker, agent]
        available = pd.notna(expected)
        if available != observed or not math.isclose(
            stored, expected if available else 50.0, abs_tol=1e-8
        ):
            raise RuntimeError(f"Stored ranking differs for {ticker} {agent}")
    return frame, sorted(set(raw.index) - official)


def write_reports(day, folder, before, raw, frame, price_date, missing_closes, statuses):
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for tab, weights in GROUPS.items():
        for factor, weight in weights.items():
            missing = set(raw.index[feature(raw, factor).isna()])
            prev = set(before.index[feature(before, factor).isna()])
            rows.append(
                [
                    str(day),
                    tab,
                    factor,
                    weight,
                    len(raw),
                    len(raw) - len(missing),
                    len(prev - missing),
                    len(missing - prev),
                    len(missing),
                    " ".join(sorted(missing)),
                ]
            )
    gaps = folder / f"nifty500-factor-pending-{day}.csv"

    def write_gaps(stream):
        writer = csv.writer(stream)
        writer.writerow(
            [
                "session",
                "tab",
                "factor",
                "default_weight",
                "universe",
                "available",
                "filled_this_run",
                "newly_missing",
                "pending",
                "pending_tickers",
            ]
        )
        writer.writerows(rows)

    write_file(gaps, write_gaps)
    ranking = frame.loc[:, [*AGENTS, "composite"]].sort_values(
        "composite", ascending=False, kind="stable"
    )
    ranking.insert(0, "rank", ranking.composite.rank(method="min", ascending=False).astype("Int64"))
    ranks = folder / f"nifty500-rankings-{day}.csv"
    write_file(ranks, lambda f: ranking.to_csv(f, index_label="ticker", float_format="%.8f"))
    partial = [k for k, v in statuses.items() if v["status"] not in ("ok", "success")]
    report = dict(
        session=str(day),
        checked_at=datetime.now(TZ).isoformat(),
        price_date=str(price_date),
        members=len(raw),
        factors=len(rows),
        verified_agent_scores=len(raw) * len(AGENTS),
        scored={k: int(frame[k].notna().sum()) for k in [*AGENTS, "composite"]},
        missing_official_closes=missing_closes,
        sources=statuses,
        incomplete_sources=partial,
        pending_file=gaps.name,
        rankings_file=ranks.name,
    )
    write_file(folder / f"nifty500-factor-run-{day}.json", lambda f: json.dump(report, f, indent=2))
    print(f"{day}: {len(raw)} members, {len(rows)} factors; {gaps}", flush=True)
    return report


def refresh(day, folder):
    now = datetime.now(UTC)
    today = now.astimezone(TZ).date()
    schedule = market_calendar().schedule(day, day)
    if schedule.empty:
        print(f"{day} is not an NSE trading session")
        return
    if schedule.iloc[0].market_close > now:
        raise ValueError("The requested NSE session has not closed yet")
    before, _ = snapshot(day)
    if before.empty or not before.index.is_unique:
        raise ValueError("Expected a nonempty, unique Nifty 500 universe")
    sources = {}
    if day == today:
        # Current vendor snapshots are timestamped when observed. Historical retries
        # replay only evidence already known on that date.
        try_source(sources, "providers", lambda: run_stage("providers", day))
        try_source(sources, "insider", lambda: refresh_insider_filings(days=90))
        first_report = market_calendar().valid_days(day - timedelta(days=240), day)[-120].date()
        try_source(sources, "short_sales", lambda: refresh_short_selling(first_report, day))
        try_source(sources, "publisher_feeds", lambda: run_stage("news", day))
        try_source(sources, "recent_listing_bars", lambda: recent_listing_bars(day, before.index))
        refresh_fundamentals(day, before.index, sources)
        pending = set(before.index[feature(before, "news_tone_7d").isna()])
        try_source(sources, "targeted_headlines", lambda: alternate_headlines.refresh(day, pending))
        try_source(sources, "headline_sentiment", lambda: run_stage("sentiment", day))
    else:
        sources["historical_replay"] = {"status": "ok", "mode": "as known on session date"}
    run_stage("scores", day)
    raw, price_date = snapshot(day)
    if set(raw.index) != set(before.index):
        raise RuntimeError("Membership changed during refresh; retry")
    frame, missing_closes = check_scores(day, raw)
    run_stage("publish", day)
    return write_reports(day, folder, before, raw, frame, price_date, missing_closes, sources)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=datetime.now(TZ).date())
    args = parser.parse_args()
    folder = load_settings().paths.log_dir / "price-coverage"
    with sync_engine().connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(490123008)")):
            raise SystemExit("A Nifty factor refresh is already running")
        try:
            report = refresh(args.date, folder)
        finally:
            lock.rollback()
            lock.execute(text("SELECT pg_advisory_unlock(490123008)"))
            lock.commit()
    if report and (report["incomplete_sources"] or report["missing_official_closes"]):
        print(
            "Incomplete sources:",
            report["incomplete_sources"],
            "missing official closes:",
            report["missing_official_closes"],
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
