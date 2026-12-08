"""Track daily report delivery separately for each recipient."""
from alembic import op

revision = "0024_crossover_email"
down_revision = "0023_technical_coverage_reports"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE public.crossover_email_delivery (
            trade_date date NOT NULL,
            recipient text NOT NULL,
            status text NOT NULL CHECK (status IN ('sending','sent','failed','unknown')),
            attempted_at timestamptz,
            sent_at timestamptz,
            detail text,
            PRIMARY KEY (trade_date, recipient)
        )
    """)


def downgrade():
    op.execute("DROP TABLE public.crossover_email_delivery")
