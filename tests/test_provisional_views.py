from datetime import date, datetime, timezone
import pandas as pd
from stock_agents.api import screener, provisional
from stock_agents.storage.publication import dataset


def test_screen_overlay_evaluates_current_candle_without_mutating_completed_history(monkeypatch):
    days = pd.bdate_range(end='2026-12-03', periods=280)
    frame = pd.DataFrame(100., index=days, columns=['TEST'])
    history = screener.History(frame.columns,frame,frame*1.1,frame*.9,frame)
    monkeypatch.setattr(screener, 'cached_history', lambda:history)
    capture = dict(revision='a',trade_date=date(2026,12,4),captured_at=datetime.now(timezone.utc),
                   payload={'TEST':dict(open=110.,high=124.,low=109.,price=123.,volume=9876,time='2026-12-04T15:29:00+05:30')})
    monkeypatch.setattr(provisional,'visible_snapshot',lambda:capture)
    result = screener.screen_snapshot(screener.Screen())
    parsed = screener.ScreenResult.model_validate(result)
    assert parsed.provisional.revision == 'a'
    row = parsed.rows[0]
    assert row.close == 123 and row.latest_price == 123 and row.latest_volume == 9876
    assert row.price_provisional and row.below_high_pct < 0
    assert row.ema_fast > row.ema_slow
    assert parsed.asof == date(2026,12,4)
    assert row.macd > row.macd_signal
    monkeypatch.setattr(provisional,'visible_snapshot',lambda:None)
    final = screener.ScreenResult.model_validate(screener.screen_snapshot(screener.Screen()))
    assert final.provisional is None and not final.rows[0].price_provisional
    assert final.rows[0].close == 100


def test_visible_snapshot_uses_newest_complete_release(monkeypatch):
    monkeypatch.setattr(provisional,'sync_engine',lambda:None)
    monkeypatch.setattr(provisional,'current',lambda engine:{'trade_date':date(2026,12,4)})
    seen=[]
    monkeypatch.setattr(provisional,'latest',lambda engine,completed_date:seen.append(completed_date))
    assert provisional.visible_snapshot() is None
    with dataset('market_'+'a'*32):
        assert provisional.visible_snapshot() is None
    assert seen == [date(2026,12,4)]


def test_stock_quote_route_returns_same_capture_and_clears_on_final(monkeypatch):
    import asyncio
    from stock_agents.api import market_feed
    async def known(session,ticker): return ticker.upper()
    monkeypatch.setattr(market_feed,'known_ticker',known)
    capture=dict(revision='b',trade_date=date(2026,12,4),captured_at=datetime.now(timezone.utc),
                 payload={'TEST':dict(price=123.,volume=456,time='2026-12-04T15:29:00+05:30')})
    monkeypatch.setattr(provisional,'visible_snapshot',lambda:capture)
    result=asyncio.run(market_feed.provisional_quote('test',None,None))
    assert result['provisional'] and result['volume']==456 and result['revision']=='b'
    assert asyncio.run(market_feed.provisional_quote('other',None,None)) is None
    monkeypatch.setattr(provisional,'visible_snapshot',lambda:None)
    assert asyncio.run(market_feed.provisional_quote('test',None,None)) is None
