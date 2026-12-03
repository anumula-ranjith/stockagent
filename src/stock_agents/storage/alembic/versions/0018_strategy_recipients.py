"""Editable strategy recipients and delivery tracking for each destination."""

from alembic import op

revision = "0018_strategy_recipients"
down_revision = "0017_strategies"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE strategies ADD COLUMN email_recipient varchar(320);
        CREATE TABLE strategy_email_deliveries (
            strategy_id uuid NOT NULL, revision varchar(64) NOT NULL, asof date NOT NULL,
            recipient varchar(320) NOT NULL, sent_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (strategy_id,revision,asof,recipient),
            FOREIGN KEY (strategy_id,revision,asof)
                REFERENCES strategy_batches(strategy_id,revision,asof) ON DELETE CASCADE
        );
        INSERT INTO strategy_email_deliveries(strategy_id,revision,asof,recipient,sent_at)
        SELECT b.strategy_id,b.revision,b.asof,lower(u.email),b.emailed_at
        FROM strategy_batches b JOIN strategies s ON s.id=b.strategy_id
        JOIN users u ON u.id=s.user_id WHERE b.emailed_at IS NOT NULL
    """)


def downgrade():
    op.drop_table("strategy_email_deliveries")
    op.drop_column("strategies", "email_recipient")
