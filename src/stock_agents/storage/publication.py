"""Immutable market generations. Operational/user tables always remain in public."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
from uuid import uuid4
from sqlalchemy import event, text

scope = ContextVar('market_dataset', default=None)
TABLES = tuple('symbology company_reference classification prices_daily corporate_actions fundamentals_pit estimates_pit news sentiment_daily agent_scores index_membership analyst_pit earnings_surprise events_calendar insider_tx inst_ownership short_interest nse_short_selling social_daily macro factor_values signals target_weights news_companies news_items news_item_companies company_news_coverage company_news_sentiment research_universe_members research_universe_snapshots short_interest_estimates short_sale_observations public_social_posts public_social_post_companies publisher_buzz publisher_buzz_companies market_signal_runs run_log quality_log'.split())


def identifier(value):
    if not re.fullmatch(r'market_[a-f0-9]{32}', value):
        raise ValueError('Invalid market release')
    return value


@contextmanager
def dataset(schema):
    token=scope.set(identifier(schema) if schema else None)
    try: yield
    finally: scope.reset(token)


def install(engine):
    @event.listens_for(engine, 'begin')
    def pin(conn):
        schema=scope.get()
        if schema:
            conn.exec_driver_sql(f'SET LOCAL search_path TO "{identifier(schema)}", public')


def current(engine, version=None):
    with dataset(None), engine.connect() as conn:
        if version:
            identifier(version)
            row=conn.execute(text("SELECT schema_name,trade_date,published_at FROM public.market_releases WHERE schema_name=:v AND status='published'"),{'v':version}).mappings().first()
        else:
            row=conn.execute(text("SELECT r.schema_name,r.trade_date,r.published_at FROM public.market_publication p JOIN public.market_releases r ON r.schema_name=p.schema_name WHERE p.id=1")).mappings().first()
        return dict(row) if row else None


def prepare(engine, run_id, day):
    """Clone one repeatable snapshot. Resume reuses exactly the original candidate."""
    with dataset(None), engine.connect().execution_options(isolation_level='REPEATABLE READ') as conn, conn.begin():
        conn.execute(text('SELECT pg_advisory_xact_lock(490122884)'))
        previous=conn.execute(text('SELECT schema_name FROM public.market_releases WHERE run_id=:r'),{'r':run_id}).scalar()
        if previous:return previous
        base=conn.execute(text('SELECT schema_name FROM public.market_publication WHERE id=1')).scalar()
        source=identifier(base) if base else 'public'
        schema='market_'+uuid4().hex
        conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        for table in TABLES:
            conn.exec_driver_sql(f'CREATE TABLE "{schema}"."{table}" (LIKE "{source}"."{table}" INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES)')
            conn.exec_driver_sql(f'INSERT INTO "{schema}"."{table}" SELECT * FROM "{source}"."{table}"')
            conn.exec_driver_sql(f'ANALYZE "{schema}"."{table}"')
            conn.exec_driver_sql(f'CREATE TRIGGER immutable_market BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON "{schema}"."{table}" FOR EACH STATEMENT EXECUTE FUNCTION public.protect_market_release()')
        conn.execute(text("INSERT INTO public.market_releases(schema_name,run_id,trade_date,status,parent_schema) VALUES (:s,:r,:d,'building',:b)"),{'s':schema,'r':run_id,'d':day,'b':base})
        return schema


def promote(engine, run_id, stages):
    """Publication pointer and successful run outcome commit together, or neither does."""
    import json
    with dataset(None), engine.begin() as conn:
        conn.execute(text('SELECT pg_advisory_xact_lock(490122884)'))
        run=conn.execute(text('SELECT status,cancel_requested FROM public.pipeline_runs WHERE id=:r FOR UPDATE'),{'r':run_id}).mappings().one()
        if run['cancel_requested']:raise RuntimeError('Publication cancelled')
        release=conn.execute(text('SELECT * FROM public.market_releases WHERE run_id=:r FOR UPDATE'),{'r':run_id}).mappings().one()
        active=conn.execute(text('SELECT schema_name FROM public.market_publication WHERE id=1 FOR UPDATE')).scalar()
        if release['status']=='published' and active==release['schema_name']:return
        if active!=release['parent_schema']:raise RuntimeError('Published base changed; rebuild required')
        from stock_agents.jobs.pipelines import PIPELINES
        if [s['name'] for s in stages] != list(PIPELINES['daily']) or any(s['status']!='success' for s in stages):
            raise RuntimeError('Incomplete pipeline cannot publish')
        conn.execute(text("UPDATE public.market_releases SET status='published',published_at=now() WHERE run_id=:r"),{'r':run_id})
        conn.execute(text('INSERT INTO public.market_publication(id,schema_name) VALUES (1,:s) ON CONFLICT(id) DO UPDATE SET schema_name=excluded.schema_name'),{'s':release['schema_name']})
        conn.execute(text("UPDATE public.pipeline_runs SET status='success',stages=CAST(:st AS jsonb),finished_at=now(),error=NULL,next_attempt_at=NULL WHERE id=:r"),{'r':run_id,'st':json.dumps(stages)})
