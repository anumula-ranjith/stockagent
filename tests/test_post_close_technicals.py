from datetime import date, datetime

import pandas as pd
import pytest

from scripts import post_close_technicals as job


DEC = {d: date(2026, 12, d) for d in range(1, 9)}


@pytest.fixture
def exchange(monkeypatch):
    class Calendar:
        def schedule(self, start, end):
            sessions = [DEC[d] for d in (3, 4, 7, 8) if start <= DEC[d] <= end]
            closes = [datetime(day.year, day.month, day.day, 15, 30, tzinfo=job.TZ) for day in sessions]
            return pd.DataFrame({"market_close": closes}, index=pd.DatetimeIndex(sessions))

    monkeypatch.setattr(job, "market_calendar", Calendar)


def test_missed_weekday_special_session_and_partial_retry(exchange):
    now = datetime(2026, 12, 8, 10, tzinfo=job.TZ)
    saved = {DEC[3]: "partial", DEC[4]: "complete"}
    assert job.due_sessions(now, saved, has_archive=lambda day: day == DEC[5]) == [DEC[3], DEC[5], DEC[7]]


def test_first_run_and_repeat_after_close(exchange):
    now = datetime(2026, 12, 7, 18, 45, tzinfo=job.TZ)
    assert job.due_sessions(now, {}, has_archive=lambda day: False) == [DEC[7]]
    assert job.due_sessions(now, {DEC[7]: "complete"}, has_archive=lambda day: False) == []


def test_no_partial_session_or_unpublished_holiday(exchange):
    now = datetime(2026, 12, 7, 11, tzinfo=job.TZ)
    for day in (DEC[6], DEC[7], DEC[8]):
        with pytest.raises(ValueError):
            job.due_sessions(now, {}, requested=day, has_archive=lambda day: False)
    assert job.due_sessions(now, {}, requested=DEC[5], has_archive=lambda day: True) == [DEC[5]]
