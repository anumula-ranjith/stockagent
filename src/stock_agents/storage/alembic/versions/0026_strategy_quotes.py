"""Independent strategy quote snapshot and latest refresh outcome."""
from alembic import op

revision = "0026_strategy_quotes"
down_revision = "0025_admin_actions"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE public.strategy_quote_feed (
        id integer PRIMARY KEY CHECK (id=1), attempted_at timestamptz, detail text,
        captured_at timestamptz, trade_date date, payload jsonb, summary jsonb
    )""")
    op.execute("INSERT INTO public.strategy_quote_feed(id) VALUES (1)")


def downgrade():
    op.execute("DROP TABLE public.strategy_quote_feed")
