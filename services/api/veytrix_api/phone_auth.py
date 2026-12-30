"""Durable limits and browser binding around the owner's Twilio Verify transport."""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from veytrix_api import auth, oidc, phone_login
from veytrix_api.models import OwnerSmsSendRow, OwnerSsoChallengeRow
from veytrix_api.settings import Settings

SEND_COOLDOWN = timedelta(seconds=60)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
MAX_SENDS_HOURLY = 5
MAX_SENDS_DAILY = 10
MAX_CHECKS = 5
PHONE_LOCK = 0x564559534D


class PhoneCodeRefused(Exception):
    def __init__(self, *, restart: bool) -> None:
        self.restart = restart
        super().__init__("That text message code was not accepted.")


@dataclass(frozen=True)
class PendingCheck:
    sid: str = field(repr=False)
    fingerprint: str = field(repr=False)
    expires_at: datetime


def _reserve_send(db: Session, old_cookie: str | None) -> datetime:
    """A reservation is charged even if the provider times out or refuses the send."""

    now = datetime.now(UTC)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": PHONE_LOCK})
    db.execute(delete(OwnerSmsSendRow).where(OwnerSmsSendRow.created_at < now - DAY))
    recent = list(db.scalars(select(OwnerSmsSendRow.created_at)))
    if (
        any(created > now - SEND_COOLDOWN for created in recent)
        or sum(created > now - HOUR for created in recent) >= MAX_SENDS_HOURLY
        or len(recent) >= MAX_SENDS_DAILY
    ):
        db.rollback()
        raise phone_login.PhoneLoginThrottled
    db.add(OwnerSmsSendRow(created_at=now))
    db.execute(delete(OwnerSsoChallengeRow).where(OwnerSsoChallengeRow.expires_at <= now))
    if old_cookie and len(old_cookie) <= 128:
        db.execute(
            delete(OwnerSsoChallengeRow).where(
                OwnerSsoChallengeRow.token_hash == auth._digest(old_cookie)
            )
        )
    db.commit()
    return now


def _store_send(db: Session, settings: Settings, sid: str, started_at: datetime) -> str:
    cookie = secrets.token_urlsafe(32)
    db.add(
        OwnerSsoChallengeRow(
            token_hash=auth._digest(cookie),
            provider="phone",
            stage="sms",
            verification_sid=sid,
            verification_attempts=0,
            credential_fingerprint=auth.credential_fingerprint(settings),
            created_at=started_at,
            expires_at=started_at + oidc.LIFETIME,
        )
    )
    db.commit()
    return cookie


async def start(db: Session, settings: Settings, old_cookie: str | None) -> str:
    if not phone_login.configured(settings):
        raise phone_login.PhoneLoginUnavailable
    started_at = await run_in_threadpool(_reserve_send, db, old_cookie)
    sid = await phone_login.send_owner_code(settings)
    return await run_in_threadpool(_store_send, db, settings, sid, started_at)


def _begin_check(db: Session, settings: Settings, cookie: str | None) -> PendingCheck:
    if not cookie or len(cookie) > 128:
        raise auth.SsoProofRefused
    row = db.scalar(
        select(OwnerSsoChallengeRow)
        .where(OwnerSsoChallengeRow.token_hash == auth._digest(cookie))
        .with_for_update()
    )
    if (
        row is None
        or row.provider != "phone"
        or row.stage != "sms"
        or not row.verification_sid
        or row.verification_attempts >= MAX_CHECKS
        or row.expires_at <= datetime.now(UTC)
        or not hmac.compare_digest(
            row.credential_fingerprint, auth.credential_fingerprint(settings)
        )
    ):
        db.rollback()
        raise auth.SsoProofRefused
    row.verification_attempts += 1
    row.stage = "sms_check"
    pending = PendingCheck(row.verification_sid, row.credential_fingerprint, row.expires_at)
    # The intermediate stage prevents a parallel request from checking the same
    # browser proof while an upstream call is in flight. No database lock waits
    # for Twilio, and a crashed request expires with the five-minute challenge.
    db.commit()
    return pending


def _complete_check(
    db: Session, settings: Settings, cookie: str, pending: PendingCheck, approved: bool
) -> str:
    row = db.scalar(
        select(OwnerSsoChallengeRow)
        .where(OwnerSsoChallengeRow.token_hash == auth._digest(cookie))
        .with_for_update()
    )
    if (
        row is None
        or row.stage != "sms_check"
        or row.provider != "phone"
        or row.verification_sid != pending.sid
        or row.expires_at <= datetime.now(UTC)
        or not hmac.compare_digest(pending.fingerprint, auth.credential_fingerprint(settings))
    ):
        db.rollback()
        raise auth.SsoProofRefused
    if not approved:
        restart = row.verification_attempts >= MAX_CHECKS
        if restart:
            db.delete(row)
        else:
            row.stage = "sms"
        db.commit()
        raise PhoneCodeRefused(restart=restart)
    db.delete(row)
    return oidc._store_identity(
        db,
        settings,
        oidc.Challenge("phone", "", "", pending.fingerprint, pending.expires_at),
        auth._digest(settings.owner_phone_e164.get_secret_value().strip()),
    )


async def verify(db: Session, settings: Settings, *, cookie: str | None, code: str) -> str:
    if not phone_login.configured(settings):
        raise phone_login.PhoneLoginUnavailable
    pending = await run_in_threadpool(_begin_check, db, settings, cookie)
    try:
        approved = await phone_login.check_owner_code(
            settings, verification_sid=pending.sid, code=code
        )
    except (phone_login.PhoneLoginUnavailable, phone_login.PhoneLoginThrottled):
        await run_in_threadpool(oidc.discard, db, cookie)
        raise
    return await run_in_threadpool(_complete_check, db, settings, cookie or "", pending, approved)
