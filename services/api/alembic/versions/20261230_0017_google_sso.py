"""Short-lived owner sign-in challenges and durable SMS send limits.

Revision ID: 0017_google_sso
Revises: 0016_owner_login
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_google_sso"
down_revision: str | None = "0016_owner_login"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "owner_sso_challenges",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=True),
        sa.Column("nonce", sa.String(128), nullable=True),
        sa.Column("code_verifier", sa.String(128), nullable=True),
        sa.Column("subject", sa.String(255), nullable=True),
        sa.Column("verification_sid", sa.String(64), nullable=True),
        sa.Column("verification_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("credential_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "provider IN ('google', 'apple', 'phone')", name="ck_owner_sso_provider"
        ),
        sa.CheckConstraint(
            "(stage = 'authorize' AND provider IN ('google', 'apple') "
            "AND state_hash IS NOT NULL AND nonce IS NOT NULL "
            "AND code_verifier IS NOT NULL AND subject IS NULL AND verification_sid IS NULL) OR "
            "(stage IN ('sms', 'sms_check') AND provider = 'phone' AND state_hash IS NULL "
            "AND nonce IS NULL AND code_verifier IS NULL AND subject IS NULL "
            "AND verification_sid IS NOT NULL) OR "
            "(stage = 'totp' AND state_hash IS NULL AND nonce IS NULL "
            "AND code_verifier IS NULL AND subject IS NOT NULL AND verification_sid IS NULL)",
            name="ck_owner_sso_challenges_stage",
        ),
        sa.CheckConstraint("verification_attempts BETWEEN 0 AND 5", name="ck_owner_sso_attempts"),
        schema="private",
    )
    op.create_index(
        "ix_owner_sso_challenges_expires_at",
        "owner_sso_challenges",
        ["expires_at"],
        schema="private",
    )
    op.execute("ALTER TABLE private.owner_sso_challenges ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE private.owner_sso_challenges FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON private.owner_sso_challenges FROM PUBLIC")
    op.execute(
        "CREATE POLICY owner_sso_challenges_owner ON private.owner_sso_challenges "
        "TO CURRENT_USER USING (true) WITH CHECK (true)"
    )
    op.create_table(
        "owner_sms_sends",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="private",
    )
    op.create_index(
        "ix_owner_sms_sends_created_at", "owner_sms_sends", ["created_at"], schema="private"
    )
    op.execute("ALTER TABLE private.owner_sms_sends ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE private.owner_sms_sends FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON private.owner_sms_sends FROM PUBLIC")
    op.execute(
        "CREATE POLICY owner_sms_sends_owner ON private.owner_sms_sends "
        "TO CURRENT_USER USING (true) WITH CHECK (true)"
    )


def downgrade() -> None:
    op.drop_table("owner_sms_sends", schema="private")
    op.drop_table("owner_sso_challenges", schema="private")
