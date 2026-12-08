"""Store validated dated Nifty 500 indicator reports independently of market generations."""
from alembic import op

revision = "0023_technical_coverage_reports"
down_revision = "0022_angel_price_publication"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE public.technical_coverage_reports (
            session date PRIMARY KEY,
            completed_at timestamptz NOT NULL,
            report jsonb NOT NULL CHECK (jsonb_typeof(report) = 'object'),
            indicator_values jsonb NOT NULL CHECK (jsonb_typeof(indicator_values) = 'object')
        )
    """)


def downgrade():
    op.execute("DROP TABLE public.technical_coverage_reports")
