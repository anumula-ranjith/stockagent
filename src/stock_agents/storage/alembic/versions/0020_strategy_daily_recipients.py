"""Store each strategy's scheduled alert recipients."""

from alembic import op

revision = "0020_strategy_daily_recipients"
down_revision = "0019_strategy_new_matches"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE strategies ADD COLUMN daily_email_recipients varchar(320)[]")


def downgrade():
    op.drop_column("strategies", "daily_email_recipients")
