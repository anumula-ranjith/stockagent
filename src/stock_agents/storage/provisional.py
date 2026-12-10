"""A complete, independently published Angel One quote snapshot.

This table is outside immutable EOD schemas. A failed or incomplete capture never
changes it; the capture transaction and snapshot replacement commit together.
"""
from __future__ import annotations

from datetime import date, datetime, UTC
import json
import math
from uuid import uuid4

from sqlalchemy import text

from stock_agents.storage.publication import dataset


def publish(conn, day: date, members, bars: dict, *, reconfirm=False) -> bool:
    """Publish only a full incoming capture, never a union of partial attempts."""
    expected = set(members)
    if not expected or set(bars) != expected:
        return False
    payload = {}
    for ticker in sorted(expected):
        bar = bars[ticker]
        stamp = bar.get('exchange_trade_at')
        if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.date() != day:
            return False
        try:
            numbers = [float(bar[k]) for k in ('open', 'high', 'low', 'close')]
            volume = bar['volume']
        except (KeyError, TypeError, ValueError, OverflowError):
            return False
        if (any(isinstance(bar[k], bool) for k in ('open', 'high', 'low', 'close'))
                or not all(math.isfinite(v) and v > 0 for v in numbers)
                or isinstance(volume, bool) or not isinstance(volume, int) or not 0 < volume < 2**63):
            return False
        opening, high, low, close = numbers
        if not low <= min(opening, close) <= max(opening, close) <= high:
            return False
        payload[ticker] = dict(price=close, volume=volume, open=opening, high=high, low=low,
                               time=stamp.isoformat())
    # Also serializes first publication, where SELECT FOR UPDATE has no row to lock.
    conn.execute(text('SELECT pg_advisory_xact_lock(490122885)'))
    previous = conn.execute(text('SELECT trade_date,payload FROM public.angel_price_publication WHERE id=1 FOR UPDATE')).mappings().first()
    if previous:
        if day < previous['trade_date']:
            return False
        if day == previous['trade_date']:
            old = previous['payload']
            for ticker in expected & old.keys():
                if (datetime.fromisoformat(payload[ticker]['time']) < datetime.fromisoformat(old[ticker]['time'])
                        or payload[ticker]['volume'] < old[ticker]['volume']):
                    return False
            if payload == old and not reconfirm:
                return False
    conn.execute(text("""INSERT INTO public.angel_price_publication(id,revision,trade_date,captured_at,payload)
        VALUES (1,:revision,:day,:captured,CAST(:payload AS jsonb))
        ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,trade_date=excluded.trade_date,
        captured_at=excluded.captured_at,payload=excluded.payload"""),
        dict(revision=uuid4().hex, day=day, captured=datetime.now(UTC), payload=json.dumps(payload, allow_nan=False)))
    return True


def latest(engine, completed_date: date | None = None) -> dict | None:
    """Return a single complete snapshot, unless the EOD release supersedes it."""
    with dataset(None), engine.connect() as conn:
        row = conn.execute(text('SELECT revision,trade_date,captured_at,payload FROM public.angel_price_publication WHERE id=1')).mappings().first()
        if not row or (completed_date is not None and row['trade_date'] <= completed_date):
            return None
        return dict(row)
