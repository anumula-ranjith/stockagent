"""Separate validated quote overlay; complete research data remains immutable."""
from stock_agents.jobs.queue import sync_engine
from stock_agents.storage.publication import current, scope
from stock_agents.storage.provisional import latest


def visible_snapshot():
    # Snapshot overlays belong to published research responses only. This also
    # avoids silently mixing raw/staging data in legacy or offline callers.
    if not scope.get():
        return None
    engine = sync_engine()
    published = current(engine)
    if not published:
        return None
    return latest(engine, completed_date=published['trade_date'])
