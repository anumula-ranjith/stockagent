"""Versioned atomic market publication; no private-account snapshots."""
from alembic import op
revision='0021_market_publication'
down_revision='0020_strategy_daily_recipients'
branch_labels=depends_on=None

def upgrade():
    op.execute("""CREATE FUNCTION public.protect_market_release() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF EXISTS(SELECT 1 FROM public.market_releases WHERE schema_name=TG_TABLE_SCHEMA AND status='published') THEN
        RAISE EXCEPTION 'Published market data is immutable';
      END IF;
      RETURN NULL;
    END $$""")
    op.execute("""CREATE TABLE public.market_releases (
        schema_name text PRIMARY KEY,run_id text NOT NULL UNIQUE,
        trade_date date NOT NULL,status text NOT NULL CHECK(status IN ('building','published')),
        parent_schema text,created_at timestamptz NOT NULL DEFAULT now(),published_at timestamptz)""")
    op.execute("""CREATE TABLE public.market_publication (
        id integer PRIMARY KEY CHECK(id=1),schema_name text NOT NULL REFERENCES public.market_releases(schema_name))""")

    op.execute("CREATE OR REPLACE FUNCTION public.finalize_market_release() RETURNS trigger LANGUAGE plpgsql AS $$\nBEGIN\n IF NEW.status='published' AND OLD.status='building' THEN\n   EXECUTE format('DELETE FROM %I.prices_daily WHERE date > $1', NEW.schema_name) USING NEW.trade_date;\n   EXECUTE format('DELETE FROM %I.agent_scores WHERE date > $1', NEW.schema_name) USING NEW.trade_date;\n END IF;\n RETURN NEW;\nEND $$")
    op.execute("CREATE TRIGGER finalize_market_release BEFORE UPDATE ON public.market_releases FOR EACH ROW EXECUTE FUNCTION public.finalize_market_release()")

def downgrade():
    op.execute('DROP TABLE public.market_publication')
    op.execute('DROP TABLE public.market_releases')
    op.execute('DROP FUNCTION public.protect_market_release()')
    op.execute('DROP FUNCTION public.finalize_market_release()')
