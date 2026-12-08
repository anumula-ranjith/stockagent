import io
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from stock_agents.ingest import nifty_history_backfill as history
from stock_agents.ingest import nifty_history_sources as source

DAY = date(2026, 12, 4)
ISIN = "INE545A01024"
PREVIOUS = "INE545A01016"
BAR = (100.0, 105.0, 99.0, 104.0, 1000, 103.0, "NEW", "EQ")
HEAD = "TckrSymb,SctySrs,ISIN,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol,LastPric,TradDt"


def zipped(body):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("bars.csv", body)
    return buf.getvalue()


def test_exact_session_and_special_series():
    payload = zipped(
        HEAD + f"\nOLD,BE,{ISIN},100,105,99,104,1000,103,{DAY}\n"
        f"OTHER,EQ,{PREVIOUS},0,0,0,0,0,0,{DAY}\n"
    )
    bars = source.exchange_bars(payload, DAY)
    assert bars[ISIN][0][3:] == (104, 1000, 103, "OLD", "BE")
    assert PREVIOUS in bars.no_trade and PREVIOUS not in bars
    with pytest.raises(ValueError, match="date"):
        source.exchange_bars(payload, DAY - timedelta(days=1))
    legacy = zipped(
        "SYMBOL,SERIES,ISIN,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,LAST,TIMESTAMP\n"
        f"OLD,EQ,{ISIN},100,105,99,104,1000,103,20-JAN-2024\n"
    )
    assert source.exchange_bars(legacy, date(2024, 1, 20))[ISIN][0][3] == 104


def test_sparse_final_archive_is_never_published(tmp_path):
    payload = zipped(HEAD + f"\nNEW,EQ,{ISIN},100,105,99,104,1000,103,{DAY}")
    nse = SimpleNamespace(_get=lambda url: SimpleNamespace(content=payload))
    with pytest.raises(ValueError, match="90%"):
        source.archive_for(nse, tmp_path, DAY, {ISIN, PREVIOUS})
    assert not (tmp_path / "bhavcopy" / f"{DAY}.zip").exists()


def test_benchmark_cache_includes_weekend_and_requests_only_tail(tmp_path):
    class Client:
        calls = []

        def eod(self, symbol, start, end):
            self.calls.append((start, end))
            return [
                {"date": str(d), "close": 100}
                for d in (date(2024, 1, 19), date(2024, 1, 20), date(2024, 1, 31), date(2024, 2, 1))
                if start <= d <= end
            ]

    client = Client()
    start = date(2024, 1, 1)
    errors = []
    first = source.benchmark_sessions(lambda: client, tmp_path, start, date(2024, 1, 31), errors)
    assert date(2024, 1, 20) in first
    assert (
        source.benchmark_sessions(lambda: client, tmp_path, start, date(2024, 1, 31), errors)
        == first
    )
    source.benchmark_sessions(lambda: client, tmp_path, start, date(2024, 2, 1), errors)
    assert client.calls == [(start, date(2024, 1, 31)), (date(2024, 1, 24), date(2024, 2, 1))]
    assert not errors


def test_adjustment_uses_exchange_close_and_rejects_mixed_basis():
    eod = dict(open=100, high=105, low=99, close=103, volume=1000, adjusted_close=101)
    factor = source.verified_factor(BAR, eod)
    assert factor * 104 == pytest.approx(101 / 103 * 104)
    assert source.verified_factor(BAR, dict(eod, volume=5000)) is None
    assert source.verified_factor(BAR, dict(eod, open=101)) is None
    left, right = DAY - timedelta(days=1), DAY + timedelta(days=1)
    bases = {left: 0.95, right: 0.95}
    assert source.bracketed_factor(DAY, 104, bases, []) == 0.95
    assert source.bracketed_factor(DAY, 104, bases, [DAY]) is None
    assert source.bracketed_factor(DAY, 104, {**bases, right: 0.99}, []) is None


def test_predecessor_requires_adjacent_unambiguous_same_class():
    before, after = source.ExchangeBars(), source.ExchangeBars()
    before[PREVIOUS], after[ISIN] = [BAR], [BAR]
    before.reported.add(PREVIOUS)
    after.reported.add(ISIN)
    assert source.predecessor_isin(ISIN, before, after) == PREVIOUS
    after.reported.add(PREVIOUS)
    assert source.predecessor_isin(ISIN, before, after) is None
    after.reported.remove(PREVIOUS)
    before[PREVIOUS][0] = (*BAR[:6], "OTHER", "EQ")
    assert source.predecessor_isin(ISIN, before, after) is None


def test_listing_and_excluded_interval():
    days = {date(2023, 10, 25), date(2023, 10, 26), date(2024, 2, 13), date(2024, 2, 14), DAY}
    members = {"FORCEMOT": ("INE451A01017", None), "HEGRAPHITE": ("INE0Y9J01020", None)}
    previously = defaultdict(set, FORCEMOT=set(days))
    errors = []
    expected = history._expected(members, days, {}, previously, errors)
    assert expected["FORCEMOT"] == {date(2023, 10, 25), date(2024, 2, 14), DAY}
    assert expected["HEGRAPHITE"] == {DAY}
    assert not errors


def test_repair_uses_current_close_and_readback_anchors(monkeypatch, tmp_path):
    first, gap, after = [DAY - timedelta(days=x) for x in (3, 2, 1)]
    bars = source.ExchangeBars()
    bars[ISIN] = [BAR]
    bars.reported.add(ISIN)
    monkeypatch.setattr(history, "archive_for", lambda *args: bars)

    class Client:
        def eod(self, *args):
            return []

    stored = {("NEW", x): (*BAR[:5], BAR[3] * 0.90) for x in (first, after)}
    vals, pending = history._repair(
        None,
        Client,
        tmp_path,
        DAY,
        DAY,
        {"NEW": (ISIN, "NEW.NSE")},
        {first, gap, after, DAY},
        {("NEW", gap), ("NEW", DAY)},
        bars,
        defaultdict(set),
        defaultdict(set),
        stored,
        [],
    )
    assert [(r["day"], r["close"], r["adjusted"]) for r in vals] == [
        (gap, 104, 93.6),
        (DAY, 104, 104),
    ]
    assert not pending


def test_final_evidence_requires_exact_members_and_price():
    matched = {"A": (100, 10), "B": (99.99, 20)}
    result = history.final_evidence(DAY, ["B", "A"], matched, [])
    assert result == history.final_evidence(
        DAY, ["A", "B"], dict(reversed(list(matched.items()))), []
    )
    changed = history.final_evidence(DAY, ["A", "B"], dict(matched, B=(99.99, 19)), [])
    assert changed["matched_rows_sha256"] != result["matched_rows_sha256"]
