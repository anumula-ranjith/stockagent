from datetime import datetime
from unittest.mock import MagicMock

import pytest

from stock_agents.jobs import pipelines, pipeline_stages
from stock_agents.storage.publication import dataset


@pytest.mark.parametrize("hour,pending,expected", [
    (15, [], False), (16, ["TMPV"], False), (16, [], True),
])
def test_early_close_requires_audited_session(monkeypatch, hour, pending, expected):
    now = datetime(2026, 12, 17, hour, tzinfo=pipelines.TZ)
    clock = MagicMock()
    clock.now.return_value = now
    monkeypatch.setattr(pipelines, "datetime", clock)
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.scalar.return_value = {
        "session": "2026-12-17", "universe": 501,
        "history_status": {"status": "complete", "members": 501,
                           "latest_official_pending": pending},
    }
    monkeypatch.setattr(pipelines, "sync_engine", lambda: engine)
    assert pipelines._verified_close_ready(now.date()) is expected
    assert not pipelines._verified_close_ready(now.date() + pipelines.timedelta(days=1))


def test_early_candidate_uses_official_candles(monkeypatch):
    day = datetime(2026, 12, 17).date()
    monkeypatch.setattr(pipelines, "latest_session", lambda: day - pipelines.timedelta(days=1))
    monkeypatch.setattr(pipelines, "_verified_close_ready", lambda d: d == day)
    writer = MagicMock()
    monkeypatch.setattr(pipeline_stages, "warehouse_writer", writer)
    monkeypatch.setattr(pipeline_stages, "coverage", lambda d: {
        "members": 501, "missing_prices": [], "invalid_prices": [],
        "missing_adjusted": [], "missing_sectors": [],
    })
    with dataset("market_" + "a" * 32):
        result = pipeline_stages.run_stage("eod", day)
    assert result["method"] == "nse_bhavcopy"
    writer.return_value.__enter__.return_value.execute.assert_called_once()
