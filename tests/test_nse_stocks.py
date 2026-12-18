from datetime import date

import pandas as pd
import pytest

from stock_agents.api import screener
from stock_agents.ingest import nse_stocks


def test_archive_series_and_date():
    day = date(2026, 12, 17)
    payload = """SctySrs,ISIN,TradDt,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol
SM,SME,2026-12-17,10,12,9,11,10
BE,TRADE,2026-12-17,10,12,9,11,100
EQ,IDLE,2026-12-17,0,0,0,11,0
N1,BOND,2026-12-17,10,12,9,11,10"""
    assert [r[0] for r in nse_stocks.candles(payload, day)] == ["SME", "TRADE"]
    with pytest.raises(ValueError, match="Wrong trading date"):
        list(nse_stocks.candles(payload, date(2026, 12, 18)))


def test_non_index_stock_indicators(monkeypatch):
    bars = [dict(date=d.date().isoformat(), open=10+i, high=13+i, low=9+i,
                 close=11+i, volume=100+i) for i, d in enumerate(pd.bdate_range("2025-01-01", periods=260))]
    monkeypatch.setattr(nse_stocks, "history", lambda ticker: bars)
    history = screener.nse_stock_history("SME", {})
    monkeypatch.setattr(screener, "chart_history", lambda: (history, None))
    report = screener.stock_indicators("SME", screener.Screen(screen_universe=True), None)
    assert report["asof"] == bars[-1]["date"]
    assert len(report["values"]["technical"]) == 25
    assert report["values"]["technical"]["sma_200"] == pytest.approx(170.5)
    assert not report["matches_filters"]
    assert history.members.empty


def test_live_candle_respects_official_close_and_series(monkeypatch):
    from stock_agents.ingest import nse_live
    from stock_agents.sources.angel_market import _index_instruments
    items = _index_instruments([{"symbol":"SME-SM","token":"42","exch_seg":"NSE"}])
    assert items["SME"].symbol == "SME-SM"
    tick = {"ticker":"SME","isin":"A","date":"2026-12-18","close":31}
    monkeypatch.setattr(nse_live, "snapshots", lambda _: {"SME":tick})
    monkeypatch.setattr(nse_stocks, "listing", lambda _: {"isin":"B"})
    assert nse_stocks.live_quote("SME") is None
    bars = [{"date":"2026-12-17","close":30}]
    assert nse_stocks.append_live(bars, tick)[-1]["close"] == 31
    official = [{"date":"2026-12-18","close":32}]
    assert nse_stocks.append_live(official, tick) == [{"date":"2026-12-18","close":32}]


def test_paper_ticker_accepts_directory_only_and_rejects_unknown(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from stock_agents.api.personal import known_ticker
    db = AsyncMock()
    db.scalar.return_value = None
    monkeypatch.setattr(nse_stocks, "listing", lambda t: {"ticker": t} if t == "SME" else None)
    assert asyncio.run(known_ticker(db, " sme ")) == "SME"
    with pytest.raises(HTTPException) as error:
        asyncio.run(known_ticker(db, "UNKNOWN"))
    assert error.value.status_code == 422
