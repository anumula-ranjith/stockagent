"""Allow scheduled strategy alerts to report only newly qualifying tickers."""

from alembic import op

revision = "0019_strategy_new_matches"
down_revision = "0018_strategy_recipients"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE strategies ADD COLUMN email_new_matches_only boolean NOT NULL DEFAULT false")


def downgrade():
    op.drop_column("strategies", "email_new_matches_only")
