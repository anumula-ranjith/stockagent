"""Add unique usernames alongside existing email logins."""
import sqlalchemy as sa
from alembic import op

revision = "0016_account_usernames"
down_revision = "0015_daily_picks"
branch_labels = depends_on = None


def upgrade():
    op.add_column("users", sa.Column("username", sa.String(32), nullable=True))
    op.create_unique_constraint("uq_users_username", "users", ["username"])


def downgrade():
    op.drop_constraint("uq_users_username", "users", type_="unique")
    op.drop_column("users", "username")
