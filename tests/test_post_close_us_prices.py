import csv
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import post_close_prices as prices

SESSION = date(2026, 12, 7)


def eod_bar(ticker, volume):
    return dict(
        code=ticker,
        date=str(SESSION),
        open=10,
        high=12,
        low=9,
        close=11,
        volume=volume,
        adjusted_close=10.75,
    )


@pytest.fixture
def feeds(monkeypatch, tmp_path):
    # Keep the bulk publication healthy while changing one observation at a time.
    bulk = {ticker: eod_bar(ticker, 100) for ticker in ("ONE", "TWO", "THREE", "FOUR", "FIVE")}
    bulk["CHECK"] = eod_bar("CHECK", 0)
    directory = [
        dict(Code=ticker, Name=ticker, Exchange="NYSE", Type="Common Stock", Currency="USD")
        for ticker in bulk
    ]
    individual = {}
    client = SimpleNamespace(
        _get=lambda endpoint: directory,
        bulk_eod=lambda exchange, day: list(bulk.values()),
        eod=lambda symbol, start, end: individual.get(symbol, []),
    )
    monkeypatch.setattr(prices.EODHDClient, "from_env", lambda: client)
    monkeypatch.setattr(
        prices,
        "load_settings",
        lambda: SimpleNamespace(paths=SimpleNamespace(raw_dir=tmp_path)),
    )
    monkeypatch.setenv("ALPACA_KEY_ID", "fixture")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "fixture")
    raw, adjusted = {}, {}

    def sip(tickers, day, adjustment):
        assert day == SESSION
        records = {"raw": raw, "all": adjusted}[adjustment]
        return {ticker: records[ticker] for ticker in tickers if ticker in records}

    monkeypatch.setattr(prices, "alpaca_bars", sip)
    return SimpleNamespace(bulk=bulk, individual=individual, raw=raw, adjusted=adjusted)


def refresh():
    report = prices.us(SESSION)
    with Path(report["snapshot"]).open(encoding="utf-8", newline="") as stream:
        rows = {row["ticker"]: row for row in csv.DictReader(stream)}
    assert len(rows) == report["expected"] == report["priced"]
    assert not report["missing"] and not report["invalid"]
    return report, rows["CHECK"]


def test_matching_sip_trade_replaces_zero_and_survives_rerun(feeds):
    first, original = refresh()
    assert first["zero_volume"] == ["CHECK"]
    assert original["source"] == "eodhd"

    feeds.raw["CHECK"] = dict(o=10.25, h=11.5, l=9.5, c=11, v=839)
    feeds.adjusted["CHECK"] = dict(c=10.5)
    corrected, current = refresh()
    assert corrected["zero_volume"] == []
    assert current["source"] == "alpaca_sip"
    assert [
        float(current[k]) for k in ("open", "high", "low", "close", "volume", "adjusted_close")
    ] == [
        10.25,
        11.5,
        9.5,
        11,
        839,
        10.5,
    ]

    # The next bulk file repeats the zero. The SIP service has no usable reply this time.
    feeds.adjusted.clear()
    again, retained = refresh()
    assert not again["zero_volume"]
    assert retained == current


@pytest.mark.parametrize(
    "raw_close,adjusted_close",
    [
        (11, None),  # A raw-only alternate must preserve the established adjusted observation.
        (
            11.5,
            10.5,
        ),  # Alternative price differs, so its volume cannot corroborate the reported zero.
    ],
)
def test_unconfirmed_sip_bar_preserves_complete_published_record(feeds, raw_close, adjusted_close):
    _, original = refresh()
    feeds.raw["CHECK"] = dict(o=10, h=12, l=9, c=raw_close, v=839)
    if adjusted_close is not None:
        feeds.adjusted["CHECK"] = dict(c=adjusted_close)
    report, retained = refresh()
    assert report["zero_volume"] == ["CHECK"]
    assert retained == original


def test_fresh_positive_eodhd_observation_can_replace_its_previous_zero(feeds):
    _, original = refresh()
    assert float(original["volume"]) == 0
    feeds.bulk["CHECK"] = eod_bar("CHECK", 725)
    report, current = refresh()
    assert current["source"] == "eodhd"
    assert float(current["volume"]) == 725
    assert not report["zero_volume"]
