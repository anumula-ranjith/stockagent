"""Isolated PostgreSQL proof of candidate isolation and atomic publication."""
from datetime import date
from uuid import uuid4
import pytest
from sqlalchemy import text
from stock_agents.storage import publication as pub
from stock_agents.jobs import pipelines,pipeline_stages
from stock_agents.jobs.pipeline_models import PipelineRun


def setup_run(engine, key):
    day=pipelines.latest_session()
    r=pipelines.submit('daily',day,key)
    return r, pub.prepare(engine,r['id'],day)


def all_stages():return [{'name':n,'status':'success'} for n in pipelines.PIPELINES['daily']]


def value(engine,schema):
    with pub.dataset(schema),engine.connect() as c:return c.scalar(text("SELECT close FROM prices_daily WHERE ticker='ATOMIC'"))


def seed(engine):
    with engine.begin() as c:
        c.execute(text("INSERT INTO prices_daily(ticker,date,known_date,source,close,volume) VALUES ('ATOMIC',:d,:d,'nse_bhavcopy',10,100)"),{'d':pipelines.latest_session()})


def test_failed_candidate_never_changes_published_data(auth_database):
    engine=auth_database;pub.install(engine);seed(engine)
    first,a=setup_run(engine,'first');pub.promote(engine,first['id'],all_stages())
    second,b=setup_run(engine,'second')
    with pub.dataset(b),engine.begin() as c:c.execute(text("UPDATE prices_daily SET close=99 WHERE ticker='ATOMIC'"))
    pipelines.set_run(second['id'],status='failed')
    assert pub.current(engine)['schema_name']==a and value(engine,a)==10 and value(engine,b)==99
    assert value(engine,None)==10
    with pytest.raises(RuntimeError):pub.promote(engine,second['id'],[{'name':'eod','status':'failed'}])
    assert pub.current(engine)['schema_name']==a


def test_atomic_switch_keeps_pinned_readers_and_private_data(auth_database):
    engine=auth_database;pub.install(engine);seed(engine)
    first,a=setup_run(engine,'first');pub.promote(engine,first['id'],all_stages())
    second,b=setup_run(engine,'second')
    with pub.dataset(b),engine.begin() as c:c.execute(text("UPDATE prices_daily SET close=20 WHERE ticker='ATOMIC'"))
    with pub.dataset(a),engine.connect() as reader:
        assert reader.scalar(text("SELECT close FROM prices_daily WHERE ticker='ATOMIC'"))==10
        pub.promote(engine,second['id'],all_stages())
        assert reader.scalar(text("SELECT close FROM prices_daily WHERE ticker='ATOMIC'"))==10
        assert reader.scalar(text("SELECT count(*) FROM public.pipeline_runs WHERE status='success'"))==2
    assert pub.current(engine)['schema_name']==b and value(engine,b)==20 and value(engine,a)==10
    with pub.dataset(b),engine.begin() as c:
        c.execute(text("INSERT INTO users(id,email,is_admin) VALUES (:id,'publication@example.test',false)"),{'id':str(uuid4())})
    with engine.connect() as c:assert c.scalar(text("SELECT count(*) FROM users"))==1
    with pytest.raises(Exception):
        with pub.dataset(b),engine.begin() as c:c.execute(text('UPDATE prices_daily SET close=777'))
    assert value(engine,b)==20


def test_cancelled_publication_and_duplicate_retry(auth_database):
    engine=auth_database;pub.install(engine);seed(engine)
    run,s=setup_run(engine,'cancel')
    assert pub.prepare(engine,run['id'],run['trade_date'])==s
    pipelines.set_run(run['id'],cancel_requested=True)
    with pytest.raises(RuntimeError):pub.promote(engine,run['id'],all_stages())
    assert pub.current(engine) is None


def test_pipeline_resume_writes_only_candidate(auth_database,monkeypatch):
    seed(auth_database);calls=[]
    def stage(name,day):
        calls.append(name)
        assert pub.scope.get()
        if name=='eod':
            from stock_agents.jobs.queue import sync_engine
            with sync_engine().begin() as c:c.execute(text("UPDATE prices_daily SET close=44 WHERE ticker='ATOMIC'"))
        return {'status':'partial' if name=='news' else 'ok'}
    monkeypatch.setattr(pipeline_stages,'run_stage',stage)
    run=pipelines.submit('daily',pipelines.latest_session(),'resume')
    pipelines.execute(run['id'])
    assert pub.current(auth_database) is None and value(auth_database,None)==10
    monkeypatch.setattr(pipeline_stages,'run_stage',lambda name,day:{'status':'ok'})
    pipelines.set_run(run['id'],next_attempt_at=None)
    pipelines.execute(run['id'])
    s=pub.current(auth_database)['schema_name']
    from stock_agents.jobs.queue import sync_engine
    assert value(sync_engine(),s)==44
    assert calls.count('eod')==1


def test_snapshot_cache_is_release_scoped_and_carries_thread_context():
    from stock_agents.common.snapshot_cache import SnapshotCache
    cache=SnapshotCache()
    for s in ['market_'+'a'*32,'market_'+'b'*32]:
        with pub.dataset(s):assert cache.get('same',lambda:pub.scope.get())==s


def test_http_requests_pin_release_and_reject_building(auth_database,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from stock_agents.api.publication import PublishedMarket
    from stock_agents.jobs.queue import sync_engine
    monkeypatch.setenv('ATOMIC_MARKET_PUBLICATION','true')
    seed(auth_database)
    first,a=setup_run(auth_database,'one');pub.promote(auth_database,first['id'],all_stages())
    second,b=setup_run(auth_database,'two')
    app=FastAPI();app.add_middleware(PublishedMarket)
    @app.get('/prices')
    def prices():return {'value':value(sync_engine(),pub.scope.get())}
    with TestClient(app) as client:
        r=client.get('/prices');assert r.json()['value']==10 and r.headers['x-market-release']==a
        assert client.get('/prices',headers={'x-market-release':b}).status_code==503
        assert client.get('/prices',headers={'x-market-release':'public'}).status_code==400
        pub.promote(auth_database,second['id'],all_stages())
        assert client.get('/prices',headers={'x-market-release':a}).headers['x-market-release']==a

def test_failure_during_pointer_commit_rolls_back_everything(auth_database):
    pub.install(auth_database);seed(auth_database)
    first,a=setup_run(auth_database,'old');pub.promote(auth_database,first['id'],all_stages())
    second,b=setup_run(auth_database,'new')
    with auth_database.begin() as c:
        c.execute(text("""CREATE FUNCTION reject_success() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
        IF NEW.status='success' THEN RAISE EXCEPTION 'injected commit failure'; END IF; RETURN NEW; END $$"""))
        c.execute(text('CREATE TRIGGER reject_success BEFORE UPDATE ON pipeline_runs FOR EACH ROW EXECUTE FUNCTION reject_success()'))
    with pytest.raises(Exception):pub.promote(auth_database,second['id'],all_stages())
    assert pub.current(auth_database)['schema_name']==a
    with auth_database.connect() as c:
        assert c.scalar(text('SELECT status FROM market_releases WHERE schema_name=:s'),{'s':b})=='building'


def test_async_reads_and_csv_keep_requested_snapshot(auth_database,monkeypatch):
    from contextlib import asynccontextmanager
    from fastapi import FastAPI,Depends
    from fastapi.testclient import TestClient
    from starlette.responses import StreamingResponse
    from stock_agents.storage.postgres import get_session,dispose_engine
    from stock_agents.storage.warehouse import connect
    from stock_agents.api.publication import PublishedMarket
    monkeypatch.setenv('ATOMIC_MARKET_PUBLICATION','true')
    seed(auth_database);r,a=setup_run(auth_database,'async-old');pub.promote(auth_database,r['id'],all_stages())
    r,b=setup_run(auth_database,'async-new')
    from stock_agents.jobs.queue import sync_engine
    with pub.dataset(b),sync_engine().begin() as c:c.execute(text("UPDATE prices_daily SET close=55 WHERE ticker='ATOMIC'"))
    pub.promote(auth_database,r['id'],all_stages())
    @asynccontextmanager
    async def lifespan(app):
        yield
        await dispose_engine()
    app=FastAPI(lifespan=lifespan);app.add_middleware(PublishedMarket)
    @app.get('/async')
    async def read(session=Depends(get_session)):
        return {'value':await session.scalar(text("SELECT close FROM prices_daily WHERE ticker='ATOMIC'"))}
    @app.get('/export.csv')
    def download():
        def rows():
            with connect(read_only=True) as db:yield str(db.execute("SELECT close FROM prices_daily WHERE ticker='ATOMIC'").scalar())
        return StreamingResponse(rows(),media_type='text/csv')
    with TestClient(app) as c:
        assert c.get('/async',headers={'x-market-release':a}).json()['value']==10
        assert c.get('/async',headers={'x-market-release':b}).json()['value']==55
        assert c.get('/export.csv',headers={'x-market-release':a}).text=='10.0'
        assert c.get('/export.csv',headers={'x-market-release':b}).text=='55.0'
