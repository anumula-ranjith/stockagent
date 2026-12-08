from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from stock_agents.api.auth import get_current_user
from stock_agents.api.screener import History, load_history, router
from stock_agents.ingest.nifty_history_backfill import final_evidence
from stock_agents.jobs import technical_coverage as coverage


def history():
    # One unconfirmed close among 20 members exercises the 95% archive gate.
    members = pd.Index([f"T{i:02d}" for i in range(20)], name="ticker")
    dates = pd.bdate_range(end="2025-03-14", periods=250)
    raw = pd.DataFrame({t: np.arange(1., 251.) for t in members}, index=dates)
    raw.loc[dates[:-6], "T01"] = np.nan
    adjusted = raw.copy()
    return History(members, adjusted, adjusted + 2, adjusted - .5, raw, open=adjusted,
                   latest_sources=dict.fromkeys(members, "nse_bhavcopy"), volume=raw * 0 + 100.)


def audit(day, members, official, missing=()):
    matched = {t: v for t, v in official.items() if t not in missing}
    return dict(status="partial" if missing else "complete", session=str(day),
                members=len(members), sessions=250, expected_bars=4994, written=0,
                raw_pending=0, adjusted_pending=0, latest_official_pending=sorted(missing),
                final_evidence=final_evidence(day, members, matched, missing),
                source_errors=[], pending_csv="private/path", coverage_csv="private/path")


def test_verified_partial_archive_and_short_histories():
    h = history()
    day = h.raw.index[-1].date()
    bars = dict.fromkeys(h.members, (250., 100))
    data = audit(day, h.members, bars, {"T00"})
    h.latest_sources["T00"] = "angel_one"
    report, values = coverage._build_report(day, h, bars, data)
    assert report["complete"] == 18 and report["universe"] == 20
    assert report["pending_values"] == 49 and len(report["indicators"]) == 25
    assert set(values["T00"].values()) == {None}
    assert values["T01"]["obv"] == 500 and values["T02"]["volume_ratio"] == 1
    for indicator in report["indicators"]:
        assert indicator["pending_tickers"] == (["T00"] if indicator["key"] == "obv" else ["T00", "T01"])
        assert "final traded NSE" in indicator["pending_reasons"]["T00"]
    assert "pending_csv" not in report["history_status"] and "source_errors" not in report["history_status"]
    assert report["history_status"]["retry_needed"] is True
    wrong = bars | {"T02": (250., 99)}
    with pytest.raises(ValueError, match="candle"):
        coverage._build_report(day, h, wrong, data)
    data["final_evidence"]["matched_rows_sha256"] = "another-file"
    with pytest.raises(ValueError, match="archive"):
        coverage._build_report(day, h, bars, data)
    with pytest.raises(ValueError, match="Insufficient"):
        coverage._build_report(day, h, bars, audit(day, h.members, bars, {"T00", "T01"}))


def test_dated_operational_replay_and_transactional_publication(auth_database):
    day = date(2025, 3, 14)
    yesterday, tomorrow = day - timedelta(days=1), day + timedelta(days=1)
    with auth_database.begin() as conn:
        conn.execute(text("""
            INSERT INTO index_membership VALUES ('NIFTY500','AAA',:before,NULL,:before),
                ('NIFTY500','FUTURE',:after,NULL,:after)
        """), {"before": yesterday, "after": tomorrow})
        conn.execute(text("""
            INSERT INTO prices_daily(ticker,date,source,open,high,low,close,volume,adj_close,known_date)
            VALUES ('AAA',:before,'angel_one',9,11,8,10,100,NULL,:before),
                   ('AAA',:before,'eodhd',9,11,8,10,100,9.5,:before),
                   ('AAA',:day,'nse_bhavcopy',49,51,48,50,101,50,:after),
                   ('AAA',:after,'nse_bhavcopy',89,91,88,90,102,90,:after)
        """), {"before": yesterday, "day": day, "after": tomorrow})
    earlier = load_history(asof=day)
    assert earlier.raw.index[-1].date() == yesterday
    replay = load_history(asof=day, price_known_on=tomorrow, verified_only=True)
    assert list(replay.members) == ["AAA"]
    assert list(replay.close["AAA"]) == [9.5, 50.]
    bars = {"AAA": (50., 101)}
    first = coverage.refresh_technical_coverage(day, history_status=audit(day, replay.members, bars))
    assert first["status"] == "ok" and first["indicators"] == 25
    stored = coverage.read_technical_coverage(day)
    assert stored == coverage.read_technical_coverage()
    degraded = audit(day, replay.members, bars)
    degraded["status"] = "partial"
    degraded["source_errors"] = ["private provider error"]
    with pytest.raises(ValueError, match="degrade"):
        coverage.refresh_technical_coverage(day, history_status=degraded)
    assert coverage.read_technical_coverage(day) == stored
    with auth_database.begin() as conn:
        conn.execute(text("UPDATE prices_daily SET adj_close=NULL WHERE ticker='AAA' AND date=:day"),
                     {"day": day})
    observed = load_history(asof=day, price_known_on=tomorrow, verified_only=True)
    assert pd.isna(observed.close["AAA"].iloc[-1]) and observed.raw["AAA"].iloc[-1] == 50


def test_authenticated_read_only_route(auth_database):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    route = "/screener/technical-coverage"
    assert client.get(route).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: object()
    response = client.get(route)
    assert response.status_code == 200 and response.json() is None
    assert client.get(route, params={"session": "2024-01-02"}).status_code == 404
    assert client.post(route).status_code == 405
