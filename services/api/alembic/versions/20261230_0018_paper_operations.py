"""Durable internal paper book and scheduled desk results. No broker orders."""

from alembic import op

revision = "0018_paper_operations"
down_revision = "0017_google_sso"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE private.paper_accounts (
                id VARCHAR(24) NOT NULL,
                mode VARCHAR(24) NOT NULL,
                starting_cash NUMERIC(36, 18) NOT NULL,
                cash NUMERIC(36, 18) NOT NULL,
                realized_pnl NUMERIC(36, 18) NOT NULL,
                fees NUMERIC(36, 18) NOT NULL,
                paused BOOLEAN NOT NULL,
                day_key DATE NOT NULL,
                week_key DATE NOT NULL,
                day_equity NUMERIC(36, 18) NOT NULL,
                week_equity NUMERIC(36, 18) NOT NULL,
                day_halted BOOLEAN NOT NULL,
                week_halted BOOLEAN NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT ck_paper_accounts_mode CHECK (mode = 'internal_paper'),
                CONSTRAINT ck_paper_accounts_cash CHECK (cash >= 0 AND starting_cash > 0 AND
        fees >= 0)
        )
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_accounts ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_accounts FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_accounts FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_accounts_owner ON private.paper_accounts TO CURRENT_USER USING
        (true) WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE TABLE private.paper_book_positions (
                id UUID NOT NULL,
                account_id VARCHAR(24) NOT NULL,
                agent_code VARCHAR(32) NOT NULL,
                symbol VARCHAR(24) NOT NULL,
                timeframe VARCHAR(8) NOT NULL,
                source_id VARCHAR(32) NOT NULL,
                quantity NUMERIC(36, 18) NOT NULL,
                entry_price NUMERIC(36, 18) NOT NULL,
                stop_price NUMERIC(36, 18) NOT NULL,
                target_price NUMERIC(36, 18) NOT NULL,
                entry_fee NUMERIC(36, 18) NOT NULL,
                mark_price NUMERIC(36, 18),
                mark_at TIMESTAMP WITH TIME ZONE,
                last_bar_at TIMESTAMP WITH TIME ZONE NOT NULL,
                opened_at TIMESTAMP WITH TIME ZONE NOT NULL,
                closed_at TIMESTAMP WITH TIME ZONE,
                PRIMARY KEY (id),
                CONSTRAINT ck_paper_positions_values CHECK (quantity > 0 AND entry_price > 0
        AND stop_price > 0 AND stop_price < entry_price AND target_price > entry_price AND
        entry_fee >= 0),
                FOREIGN KEY(account_id) REFERENCES private.paper_accounts (id)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_paper_positions_open ON private.paper_book_positions (closed_at,
        agent_code, symbol)
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_book_positions ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_book_positions FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_book_positions FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_book_positions_owner ON private.paper_book_positions TO
        CURRENT_USER USING (true) WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE TABLE private.paper_trades (
                id UUID NOT NULL,
                account_id VARCHAR(24) NOT NULL,
                position_id UUID NOT NULL,
                idempotency_key VARCHAR(180) NOT NULL,
                agent_code VARCHAR(32) NOT NULL,
                symbol VARCHAR(24) NOT NULL,
                side VARCHAR(4) NOT NULL,
                quantity NUMERIC(36, 18) NOT NULL,
                price NUMERIC(36, 18) NOT NULL,
                fee NUMERIC(36, 18) NOT NULL,
                realized_pnl NUMERIC(36, 18) NOT NULL,
                reason VARCHAR(64) NOT NULL,
                source_id VARCHAR(32) NOT NULL,
                bar_at TIMESTAMP WITH TIME ZONE NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT uq_paper_trades_idempotency UNIQUE (idempotency_key),
                CONSTRAINT ck_paper_trades_side CHECK (side IN ('buy', 'sell')),
                CONSTRAINT ck_paper_trades_values CHECK (quantity > 0 AND price > 0 AND fee >=
        0),
                FOREIGN KEY(account_id) REFERENCES private.paper_accounts (id),
                FOREIGN KEY(position_id) REFERENCES private.paper_book_positions (id)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_paper_trades_created ON private.paper_trades (created_at)
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_trades ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_trades FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_trades FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_trades_owner ON private.paper_trades TO CURRENT_USER USING (true)
        WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE TABLE private.paper_analyses (
                id UUID NOT NULL,
                agent_code VARCHAR(32) NOT NULL,
                symbol VARCHAR(24) NOT NULL,
                timeframe VARCHAR(8) NOT NULL,
                source_id VARCHAR(32) NOT NULL,
                data_at TIMESTAMP WITH TIME ZONE,
                created_at TIMESTAMP WITH TIME ZONE NOT NULL,
                status VARCHAR(16) NOT NULL,
                summary VARCHAR(1000) NOT NULL,
                details JSONB NOT NULL,
                pending JSONB,
                PRIMARY KEY (id),
                CONSTRAINT uq_paper_analyses_desk_symbol UNIQUE (agent_code, symbol,
        timeframe)
        )
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_analyses ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_analyses FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_analyses FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_analyses_owner ON private.paper_analyses TO CURRENT_USER USING
        (true) WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE TABLE private.paper_desks (
                agent_code VARCHAR(32) NOT NULL,
                job_kind VARCHAR(48) NOT NULL,
                state VARCHAR(16) NOT NULL,
                heartbeat_at TIMESTAMP WITH TIME ZONE NOT NULL,
                last_success_at TIMESTAMP WITH TIME ZONE,
                next_run_at TIMESTAMP WITH TIME ZONE NOT NULL,
                interval_seconds INTEGER NOT NULL,
                source_id VARCHAR(64) NOT NULL,
                data_at TIMESTAMP WITH TIME ZONE,
                block_reason VARCHAR(120),
                latest_result_id UUID,
                latest_summary VARCHAR(1000) NOT NULL,
                PRIMARY KEY (agent_code),
                CONSTRAINT ck_paper_desks_state CHECK (state IN ('idle', 'running', 'blocked',
        'paused', 'failed'))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_desks ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_desks FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_desks FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_desks_owner ON private.paper_desks TO CURRENT_USER USING (true)
        WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE TABLE private.paper_events (
                id UUID NOT NULL,
                agent_code VARCHAR(32) NOT NULL,
                event_type VARCHAR(48) NOT NULL,
                occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,
                summary VARCHAR(1000) NOT NULL,
                details JSONB NOT NULL,
                fingerprint VARCHAR(200) NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT uq_paper_events_fingerprint UNIQUE (fingerprint)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_paper_events_occurred ON private.paper_events (occurred_at)
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_events ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_events FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_events FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_events_owner ON private.paper_events TO CURRENT_USER USING (true)
        WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE TRIGGER paper_trades_no_update BEFORE UPDATE ON private.paper_trades FOR EACH
        ROW EXECUTE FUNCTION private.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER paper_trades_no_delete BEFORE DELETE ON private.paper_trades FOR EACH
        ROW EXECUTE FUNCTION private.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER paper_events_no_update BEFORE UPDATE ON private.paper_events FOR EACH
        ROW EXECUTE FUNCTION private.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER paper_events_no_delete BEFORE DELETE ON private.paper_events FOR EACH
        ROW EXECUTE FUNCTION private.reject_mutation()
        """
    )

    op.execute(
        """
        ALTER TABLE private.model_calls ADD COLUMN credential_fingerprint VARCHAR(64)
        """
    )
    op.execute(
        """
        CREATE TABLE private.paper_broker_status (
                id VARCHAR(24) NOT NULL,
                state VARCHAR(24) NOT NULL,
                checked_at TIMESTAMP WITH TIME ZONE NOT NULL,
                account_status VARCHAR(32),
                trading_blocked BOOLEAN,
                error_class VARCHAR(64),
                details JSONB NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT ck_paper_broker_provider CHECK (id = 'alpaca-paper'),
                CONSTRAINT ck_paper_broker_state CHECK (state IN ('connected', 'disconnected',
        'error', 'not_configured'))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_broker_status ENABLE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        ALTER TABLE private.paper_broker_status FORCE ROW LEVEL SECURITY
        """
    )
    op.execute(
        """
        REVOKE ALL ON private.paper_broker_status FROM PUBLIC
        """
    )
    op.execute(
        """
        CREATE POLICY paper_broker_status_owner ON private.paper_broker_status TO CURRENT_USER
        USING (true) WITH CHECK (true)
        """
    )


def downgrade() -> None:
    op.drop_column("model_calls", "credential_fingerprint", schema="private")
    op.drop_table("paper_broker_status", schema="private")
    op.drop_table("paper_events", schema="private")
    op.drop_table("paper_desks", schema="private")
    op.drop_table("paper_analyses", schema="private")
    op.drop_table("paper_trades", schema="private")
    op.drop_table("paper_book_positions", schema="private")
    op.drop_table("paper_accounts", schema="private")
