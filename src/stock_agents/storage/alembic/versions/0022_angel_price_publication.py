"""Atomic complete provisional Angel One capture, separate from final EOD releases."""
from alembic import op

revision = '0022_angel_price_publication'
down_revision = '0021_market_publication'
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE public.angel_price_publication (
        id integer PRIMARY KEY CHECK (id=1), revision text NOT NULL,
        trade_date date NOT NULL, captured_at timestamptz NOT NULL,
        payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object' AND payload <> '{}'::jsonb))""")


def downgrade():
    op.execute('DROP TABLE public.angel_price_publication')
