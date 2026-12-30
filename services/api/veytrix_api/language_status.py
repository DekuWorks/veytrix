"""Durable provider evidence and the existing five-cent rolling spend guard.

A charged reservation is committed before the network call. Its zero-cost
outcome is appended separately, so a failed request, disconnected browser, or
caller rollback cannot reclaim the budget. Only metadata is stored: no key,
prompt, market data, or completion text.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, or_, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from veytrix_api.models import ModelCallRow, PaperBrokerStatusRow

if TYPE_CHECKING:
    from veytrix_api.claude_provider import Speech

BUDGET_LOCK_KEY = 861_947_022
PROBE_LOCK_KEY = 861_947_023
WINDOW = timedelta(hours=24)
VERIFICATION_TTL = timedelta(minutes=15)
PROBE_COOLDOWN = timedelta(seconds=60)
CALL_USD = Decimal("0.01")
SPEND_CAP_USD = Decimal("0.05")
MAX_CALLS = 6
RESERVED = "request_reserved"
NOT_SENT = "request_not_sent"
_ERROR = re.compile(r"^[A-Za-z_]+(?:[:_][1-5][0-9]{2})?$")
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MESSAGE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class BudgetUnavailable(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Reservation:
    engine: Engine
    agent_code: str
    fingerprint: str
    model: str


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _stamp(value: datetime | None) -> str | None:
    return _aware(value).isoformat() if value is not None else None


def credential_fingerprint() -> str | None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    return hashlib.sha256(("veytrix-anthropic-v1:" + key).encode()).hexdigest()


def _safe_error(value: str | None) -> str | None:
    return (
        value
        if value is None or (len(value) <= 64 and _ERROR.fullmatch(value))
        else "provider_error"
    )


def _safe_model(value: str | None) -> str:
    return value if value and _MODEL.fullmatch(value) else "claude-haiku-4-5"


def reserve_attempt(db: Session | None, code: str, model: str) -> Reservation:
    """Atomically reserve spend across API/worker processes and key rotations."""

    fingerprint = credential_fingerprint()
    if fingerprint is None:
        raise BudgetUnavailable("missing_key")
    if db is None:
        raise BudgetUnavailable("budget_store_unavailable")
    try:
        bind = db.get_bind()
        engine = bind.engine if isinstance(bind, Connection) else bind
        if not isinstance(engine, Engine) or engine.dialect.name != "postgresql":
            raise BudgetUnavailable("budget_store_unavailable")
        with Session(engine) as ledger:
            ledger.execute(select(func.pg_advisory_xact_lock(BUDGET_LOCK_KEY)))
            now = _now()
            count, spent = ledger.execute(
                select(func.count(), func.coalesce(func.sum(ModelCallRow.estimated_usd), 0)).where(
                    ModelCallRow.created_at >= now - WINDOW, ModelCallRow.estimated_usd > 0
                )
            ).one()
            if int(count) >= MAX_CALLS or Decimal(spent) + CALL_USD > SPEND_CAP_USD:
                raise BudgetUnavailable("budget_exhausted")
            ledger.add(
                ModelCallRow(
                    id=uuid.uuid4(),
                    agent_code=code,
                    model=_safe_model(model),
                    provider_message_id=None,
                    estimated_usd=CALL_USD,
                    error_class=RESERVED,
                    credential_fingerprint=fingerprint,
                    created_at=now,
                )
            )
            ledger.commit()
        return Reservation(engine, code, fingerprint, _safe_model(model))
    except BudgetUnavailable:
        raise
    except Exception:
        raise BudgetUnavailable("budget_store_unavailable") from None


def finish_attempt(reservation: Reservation, spoken: Speech) -> bool:
    """Append only the provider result; never persist text or release its reservation."""

    identifier = spoken.provider_message_id
    if not identifier or not _MESSAGE_ID.fullmatch(identifier):
        identifier = None
    error = _safe_error(spoken.error_class) if spoken.networked else NOT_SENT
    if spoken.networked and not identifier and error is None:
        error = "missing_provider_id"
    try:
        with Session(reservation.engine) as ledger:
            ledger.add(
                ModelCallRow(
                    id=uuid.uuid4(),
                    agent_code=reservation.agent_code,
                    model=_safe_model(spoken.model or reservation.model),
                    provider_message_id=identifier,
                    estimated_usd=Decimal(0),
                    error_class=error,
                    credential_fingerprint=reservation.fingerprint,
                    created_at=_now(),
                )
            )
            ledger.commit()
        return True
    except Exception:
        # The original reservation remains charged even if this write fails.
        return False


def _completed():
    return or_(
        ModelCallRow.error_class.is_(None),
        ModelCallRow.error_class.not_in((RESERVED, NOT_SENT)),
    )


def latest_attempt(db: Session, fingerprint: str | None = None) -> ModelCallRow | None:
    current = fingerprint or credential_fingerprint()
    if current is None:
        return None
    return db.scalar(
        select(ModelCallRow)
        .where(ModelCallRow.credential_fingerprint == current, _completed())
        .order_by(ModelCallRow.created_at.desc(), ModelCallRow.id.desc())
        .limit(1)
    )


def language_state(db: Session, *, now: datetime | None = None) -> dict:
    """Last verified result for this process's current key, never a network request."""

    current = _aware(now or _now())
    fingerprint = credential_fingerprint()
    latest = latest_attempt(db, fingerprint) if fingerprint is not None else None
    success = None
    if fingerprint is not None:
        success = db.scalar(
            select(ModelCallRow)
            .where(
                ModelCallRow.credential_fingerprint == fingerprint,
                ModelCallRow.error_class.is_(None),
                ModelCallRow.provider_message_id.is_not(None),
            )
            .order_by(ModelCallRow.created_at.desc(), ModelCallRow.id.desc())
            .limit(1)
        )
    connected = bool(
        latest is not None
        and latest.error_class is None
        and latest.provider_message_id
        and timedelta(0) <= current - _aware(latest.created_at) <= VERIFICATION_TTL
    )
    error = (
        "missing_key"
        if fingerprint is None
        else "not_verified"
        if latest is None
        else _safe_error(latest.error_class)
        if latest.error_class
        else "verification_expired"
        if not connected
        else None
    )
    spent = Decimal(
        db.scalar(
            select(func.coalesce(func.sum(ModelCallRow.estimated_usd), 0)).where(
                ModelCallRow.created_at >= current - WINDOW
            )
        )
        or 0
    )
    broker = db.get(PaperBrokerStatusRow, "alpaca-paper")
    broker_fresh = bool(
        broker is not None
        and timedelta(0) <= current - _aware(broker.checked_at) <= timedelta(seconds=120)
    )
    broker_connected = bool(
        broker_fresh
        and broker.state == "connected"
        and broker.account_status == "ACTIVE"
        and broker.trading_blocked is False
    )
    broker_error = (
        "not_verified"
        if broker is None
        else "verification_expired"
        if not broker_fresh
        else _safe_error(broker.error_class)
        or (None if broker_connected else "paper_account_unavailable")
    )
    return {
        "claude": "connected" if connected else "disconnected",
        "connected": connected,
        "credential_present": fingerprint is not None,
        "speech_origin": "model_generated" if connected else "simulated",
        "error_class": error,
        "last_verified_at": _stamp(success.created_at) if success else None,
        "last_attempt_at": _stamp(latest.created_at) if latest else None,
        "model": success.model if success else None,
        "estimated_reserved_usd_24h": format(spent, "f"),
        "estimated_budget_usd_24h": format(SPEND_CAP_USD, "f"),
        "budget_remaining_calls": max(0, int((SPEND_CAP_USD - spent) / CALL_USD)),
        "alpaca_paper": "connected" if broker_connected else "disconnected",
        "alpaca_checked_at": _stamp(broker.checked_at) if broker else None,
        "alpaca_error_class": broker_error,
    }


def run_probe(db: Session) -> dict:
    """One authenticated, owner-requested fixed probe; recent attempts are reused."""

    from veytrix_api.claude_provider import converse

    if not db.scalar(select(func.pg_try_advisory_xact_lock(PROBE_LOCK_KEY))):
        return {
            **language_state(db),
            "probe_performed": False,
            "probe_skipped_reason": "probe_in_progress",
        }
    now = _now()
    latest = latest_attempt(db)
    if latest is not None and timedelta(0) <= now - _aware(latest.created_at) < PROBE_COOLDOWN:
        return {
            **language_state(db, now=now),
            "probe_performed": False,
            "probe_skipped_reason": "recent_provider_result",
        }
    spoken = converse(
        "SUPERVISOR-01",
        "Reply with the single word ready.",
        facts="The owner requested a connectivity check. No market data or task was supplied.",
        db=db,
    )
    return {
        **language_state(db),
        "probe_performed": spoken.networked,
        "probe_error_class": _safe_error(spoken.error_class),
        "probe_skipped_reason": None if spoken.networked else _safe_error(spoken.error_class),
    }
