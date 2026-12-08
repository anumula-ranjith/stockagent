"""Account access, daily report archive and recipient preferences."""
from alembic import op

revision = "0025_admin_actions"
down_revision = "0024_crossover_email"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE public.users ADD COLUMN suspended boolean NOT NULL DEFAULT false")
    op.execute("""CREATE TABLE public.crossover_email_preference (
        recipient text PRIMARY KEY, paused boolean NOT NULL DEFAULT false)""")
    op.execute("""CREATE TABLE public.crossover_email_report (
        trade_date date PRIMARY KEY, subject text NOT NULL, plain text NOT NULL, html text NOT NULL)""")


def downgrade():
    op.execute("DROP TABLE public.crossover_email_report, public.crossover_email_preference")
    op.execute("ALTER TABLE public.users DROP COLUMN suspended")
