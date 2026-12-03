from datetime import datetime
import numpy as np
import pandas as pd
from stock_agents.api.screener import History, Screen, evaluate, TZ


def sample():
    prices=pd.DataFrame({'NEW':[10.,9,8,7,6,5,4,20],'OLD':[1.,2,3,4,5,6,7,8],
                         'GAP':[10.,9,8,7,6,5,np.nan,20]},index=pd.date_range(end=datetime.now(TZ).date(),periods=8))
    return History(prices.columns,prices,prices+1,prices-1,prices)


def test_only_new_today_crosses_and_shows_both_sides():
    result=evaluate(sample(),Screen(ema_fast=2,ema_slow=3,ema_rule='cross_up',session_scope='today'))
    assert [r['ticker'] for r in result['rows']]==['NEW']
    row=result['rows'][0]
    assert row['ema_previous_fast']<=row['ema_previous_slow']
    assert row['ema_fast']>row['ema_slow']
    assert row['ema_cross']=='up'
    above=evaluate(sample(),Screen(ema_fast=2,ema_slow=3,ema_rule='above'))
    assert 'OLD' in [r['ticker'] for r in above['rows']]


def test_today_does_not_substitute_old_session():
    h=sample()
    for frame in (h.close,h.high,h.low,h.raw):
        # raw and close share the same frame in this fixture.
        if frame.index[-1].date()==datetime.now(TZ).date():frame.index=frame.index-pd.Timedelta(days=1)
    result=evaluate(h,Screen(ema_fast=2,ema_slow=3,ema_rule='cross_up',session_scope='today'))
    assert result['rows']==[] and 'No stored price bars for today' in result['screen_notice']
    assert evaluate(h,Screen(ema_fast=2,ema_slow=3,ema_rule='cross_up'))['rows']


def test_historical_event_values_correspond_to_event_session():
    h=sample()
    h.close.loc[:,'NEW']=[10.,9,8,7,6,5,20,21]
    result=evaluate(h,Screen(ema_fast=2,ema_slow=3,ema_rule='cross_up',ema_sessions_ago=1))
    row=next(r for r in result['rows'] if r['ticker']=='NEW')
    assert row['ema_event_fast']>row['ema_event_slow']
    assert row['ema_previous_fast']<=row['ema_previous_slow']
    assert row['ema_event_fast']!=row['ema_fast']


def test_query_filters_round_trip_through_authenticated_api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from stock_agents.api import screener,auth
    app=FastAPI();app.include_router(screener.router)
    monkeypatch.setattr(screener,'cached_history',sample)
    body=dict(index_code='NIFTY500',ema_fast=2,ema_slow=3,ema_rule='cross_up',ema_sessions_ago=0,session_scope='today')
    client=TestClient(app)
    assert client.post('/screener/run',json=body).status_code==401
    app.dependency_overrides[auth.get_current_user]=lambda: object()
    response=client.post('/screener/run',json=body)
    assert response.status_code==200
    assert [row['ticker'] for row in response.json()['rows']]==['NEW']
    assert response.json()['rows'][0]['ema_event_fast'] is not None
