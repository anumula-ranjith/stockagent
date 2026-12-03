"""Saved crossover strategies, immutable daily history and portfolio candidates."""

from alembic import op

revision = "0017_strategies"
down_revision = "0016_account_usernames"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE strategies (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name varchar(80) NOT NULL, config jsonb NOT NULL, revision varchar(64) NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            email_enabled boolean NOT NULL DEFAULT false,
            run_hour integer NOT NULL DEFAULT 19 CHECK (run_hour BETWEEN 16 AND 23),
            run_minute integer NOT NULL DEFAULT 0 CHECK (run_minute BETWEEN 0 AND 59),
            portfolio_id uuid REFERENCES portfolio_accounts(id) ON DELETE SET NULL,
            portfolio_signal varchar(20) NOT NULL DEFAULT 'extreme_buy'
                CHECK (portfolio_signal IN ('buy','extreme_buy')),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX strategies_user_idx ON strategies(user_id);
        CREATE TABLE strategy_batches (
            strategy_id uuid NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
            revision varchar(64) NOT NULL, asof date NOT NULL,
            config jsonb NOT NULL, result jsonb NOT NULL,
            saved_at timestamptz NOT NULL DEFAULT now(), emailed_at timestamptz,
            email_error text,
            PRIMARY KEY (strategy_id, revision, asof)
        );
        CREATE TABLE strategy_candidates (
            portfolio_id uuid NOT NULL REFERENCES portfolio_accounts(id) ON DELETE CASCADE,
            strategy_id uuid NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
            revision varchar(64) NOT NULL, asof date NOT NULL,
            ticker text NOT NULL, signal varchar(20) NOT NULL, details jsonb NOT NULL,
            PRIMARY KEY (portfolio_id, strategy_id, revision, asof, ticker)
        )
    """)


def downgrade():
    op.drop_table("strategy_candidates")
    op.drop_table("strategy_batches")
    op.drop_table("strategies")
