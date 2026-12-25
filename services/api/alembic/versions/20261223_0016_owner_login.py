"""Owner sessions and sign-in attempts for hosted mode.

Only a SHA-256 of each session token is stored. An attempt row holds no
password, no code, and only a hash of the caller's address. Local mode never
writes to either table.

Revision ID: 0016_owner_login
Revises: 0015_desk_runs
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_owner_login"
down_revision: str | None = "0015_desk_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "owner_sessions",
        sa.Column("token_hash", sa.String(length=64), primary_key=True),
        sa.Column("credential_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        schema="private",
    )
    op.create_table(
        "login_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("client_hash", sa.String(length=64), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("totp_step", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="private",
    )
    op.create_index(
        "ix_login_attempts_created_at", "login_attempts", ["created_at"], schema="private"
    )
    for table in ("owner_sessions", "login_attempts"):
        op.execute(f"ALTER TABLE private.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE private.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON private.{table} FROM PUBLIC")


def downgrade() -> None:
    op.drop_table("login_attempts", schema="private")
    op.drop_table("owner_sessions", schema="private")
