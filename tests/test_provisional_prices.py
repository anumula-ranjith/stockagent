"""PostgreSQL regression checks for all-or-nothing provisional price publication."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from stock_agents.storage import provisional

DAY = date(2026, 12, 4)
TZ = ZoneInfo('Asia/Kolkata')


def bars(price=100, minute=20, volume=1000):
    return {ticker: dict(open=95, high=120, low=90, close=price, volume=volume,
                         exchange_trade_at=datetime(2026, 12, 4, 15, minute, tzinfo=TZ))
            for ticker in ('ONE', 'TWO')}


def test_partial_invalid_and_regressive_captures_keep_last_complete(auth_database):
    engine = auth_database
    with engine.begin() as conn:
        assert provisional.publish(conn, DAY, ['ONE','TWO'], bars())
    first = provisional.latest(engine)
    assert set(first['payload']) == {'ONE','TWO'}
    attempts = []
    partial = bars(110, 21, 1100); partial.pop('TWO'); attempts.append(partial)
    invalid = bars(110,21,1100); invalid['TWO']['close'] = float('nan'); attempts.append(invalid)
    attempts.append(bars(99,19,999))
    lower_volume = bars(110,21,999); attempts.append(lower_volume)
    for attempt in attempts:
        with engine.begin() as conn:
            assert not provisional.publish(conn, DAY, ['ONE','TWO'], attempt)
        assert provisional.latest(engine) == first
    with engine.begin() as conn:
        assert provisional.publish(conn, DAY, ['ONE','TWO'], bars(110,21,1100))
    assert provisional.latest(engine)['payload']['ONE']['price'] == 110
    assert provisional.latest(engine)['revision'] != first['revision']


def test_transaction_failure_preserves_snapshot_and_final_eod_supersedes(auth_database):
    engine = auth_database
    with engine.begin() as conn:
        assert provisional.publish(conn, DAY, ['ONE','TWO'], bars())
    first = provisional.latest(engine)
    with pytest.raises(RuntimeError, match='injected failure'):
        with engine.begin() as conn:
            assert provisional.publish(conn, DAY, ['ONE','TWO'], bars(110,21,1100))
            raise RuntimeError('injected failure')
    assert provisional.latest(engine) == first
    assert provisional.latest(engine, DAY-timedelta(days=1)) == first
    assert provisional.latest(engine, DAY) is None
    assert provisional.latest(engine, DAY+timedelta(days=1)) is None
    older = bars()
    for row in older.values():row['exchange_trade_at'] -= timedelta(days=1)
    with engine.begin() as conn:
        assert not provisional.publish(conn, DAY-timedelta(days=1), ['ONE','TWO'], older)
    assert provisional.latest(engine) == first


def test_capture_hook_does_not_publish_union_of_partial_attempts(auth_database,monkeypatch):
    from sqlalchemy import text
    from stock_agents.ingest import angel_prices
    from stock_agents.sources.angel_market import Instrument
    engine = auth_database
    with engine.begin() as conn:
        for ticker in ('ONE','TWO'):
            conn.execute(text('INSERT INTO symbology(ticker,active) VALUES (:ticker,true)'),{'ticker':ticker})
            conn.execute(text("INSERT INTO index_membership(ticker,index_code,joined_on,known_on) VALUES (:ticker,'NIFTY500',:day,:day)"),{'ticker':ticker,'day':DAY})
    def quotes(tickers):
        return [(Instrument(t,t+'-EQ',str(i)),dict(exchTradeTime='04-Dec-2026 15:20:00',
                  open=95,high=120,low=90,ltp=100,tradeVolume='1000')) for i,t in enumerate(tickers)]
    for tickers in (['ONE'],['TWO']):
        monkeypatch.setattr(angel_prices,'fetch_full_quotes',lambda *_:quotes(tickers))
        with engine.begin() as conn:result=angel_prices.refresh_angel_prices(conn,DAY)
        assert not result['provisional_published']
        assert provisional.latest(engine) is None
    # Full stored coverage alone is insufficient; a complete incoming capture publishes.
    assert result['priced']==2 and result['status']=='ok' and not result['capture_complete']
    monkeypatch.setattr(angel_prices,'fetch_full_quotes',lambda *_:quotes(['ONE','TWO']))
    with engine.begin() as conn:result=angel_prices.refresh_angel_prices(conn,DAY)
    assert result['provisional_published'] and result['capture_complete']
    assert len(provisional.latest(engine)['payload'])==2
