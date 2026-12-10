"""Store user-defined price levels for each portfolio ticker."""
from alembic import op

revision = "0027_holding_levels"
down_revision = "0026_strategy_quotes"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE portfolio_accounts ADD COLUMN holding_levels jsonb NOT NULL DEFAULT '{}'::jsonb")


def downgrade():
    op.drop_column("portfolio_accounts", "holding_levels")
