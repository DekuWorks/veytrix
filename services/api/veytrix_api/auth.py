"""Owner sign-in for hosted mode. One owner, no accounts table, no sign-up.

`OwnerAuthMiddleware` denies every HTTP path unless it is listed in `OPEN_ROUTES`
or the request carries a live session. A route added later is private without
anyone remembering to protect it. Local mode does not install the middleware.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http.cookies import CookieError, SimpleCookie

from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from veytrix_api.credentials import (
    matching_step,
    parse_password_hash,
    parse_totp_secret,
    verify_password,
)
from veytrix_api.middleware import HEALTH_ROUTE
from veytrix_api.models import LoginAttemptRow, OwnerSessionRow
from veytrix_api.settings import Settings

logger = logging.getLogger("veytrix")

# The `__Host-` prefix makes a browser refuse the cookie unless it is Secure, has
# Path=/, and has no Domain. A sibling subdomain therefore cannot set it.
COOKIE_NAME = "__Host-veytrix_session"
ABSOLUTE_LIFETIME = timedelta(days=7)
IDLE_LIFETIME = timedelta(hours=24)
TOUCH_AFTER = timedelta(minutes=5)

ATTEMPT_WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_CLIENT = 5
MAX_FAILURES_TOTAL = 30
ATTEMPT_RETENTION = timedelta(days=30)
LOGIN_LOCK = 0x5645595452  # any fixed key; serialises sign-in attempts

LOGIN_PATH = "/api/v1/auth/login"
OPEN_ROUTES = frozenset({HEALTH_ROUTE, ("POST", LOGIN_PATH)})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class LoginRefused(Exception):
    """Wrong password or code. The caller is not told which."""


class LoginThrottled(Exception):
    """Too many recent failures."""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def credential_fingerprint(settings: Settings) -> str:
    """Changes when the password or authenticator secret changes, which ends old sessions."""

    return _digest(
        settings.owner_password_hash.get_secret_value().strip()
        + "\n"
        + settings.owner_totp_secret.get_secret_value().strip()
    )


def _failures(db: Session, since: datetime, client_hash: str | None = None) -> int:
    query = (
        select(func.count())
        .select_from(LoginAttemptRow)
        .where(LoginAttemptRow.succeeded.is_(False), LoginAttemptRow.created_at >= since)
    )
    if client_hash is not None:
        query = query.where(LoginAttemptRow.client_hash == client_hash)
    return int(db.scalar(query) or 0)


def sign_in(
    db: Session,
    settings: Settings,
    *,
    password: str,
    code: str,
    client: str,
    now: datetime | None = None,
) -> str:
    """Check both factors, then store a session. Returns the cookie value."""

    moment = now or datetime.now(UTC)
    client_hash = _digest(client)
    # One attempt at a time, so parallel guesses cannot all pass the same count.
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOGIN_LOCK})
    since = moment - ATTEMPT_WINDOW
    if (
        _failures(db, since, client_hash) >= MAX_FAILURES_PER_CLIENT
        or _failures(db, since) >= MAX_FAILURES_TOTAL
    ):
        db.rollback()
        raise LoginThrottled

    stored = parse_password_hash(settings.owner_password_hash.get_secret_value())
    secret = parse_totp_secret(settings.owner_totp_secret.get_secret_value())
    password_ok = verify_password(password, stored)
    step = matching_step(secret, code, moment.timestamp())
    last_step = db.scalar(select(func.max(LoginAttemptRow.totp_step)))
    code_ok = step is not None and (last_step is None or step > last_step)
    succeeded = password_ok and code_ok

    db.execute(
        delete(LoginAttemptRow).where(LoginAttemptRow.created_at < moment - ATTEMPT_RETENTION)
    )
    db.add(
        LoginAttemptRow(
            id=uuid.uuid4(),
            client_hash=client_hash,
            succeeded=succeeded,
            totp_step=step if succeeded else None,
            created_at=moment,
        )
    )
    if not succeeded:
        db.commit()
        raise LoginRefused

    token = secrets.token_urlsafe(32)
    db.execute(delete(OwnerSessionRow).where(OwnerSessionRow.expires_at < moment))
    db.add(
        OwnerSessionRow(
            token_hash=_digest(token),
            credential_fingerprint=credential_fingerprint(settings),
            created_at=moment,
            last_seen_at=moment,
            expires_at=moment + ABSOLUTE_LIFETIME,
        )
    )
    db.commit()
    return token


def session_expiry(
    db: Session, settings: Settings, token: str | None, now: datetime | None = None
) -> datetime | None:
    """Return when a live session ends, or None when there is no live session."""

    if not token or len(token) > 128:
        return None
    moment = now or datetime.now(UTC)
    row = db.get(OwnerSessionRow, _digest(token))
    if (
        row is None
        or row.expires_at <= moment
        or row.last_seen_at + IDLE_LIFETIME <= moment
        or not hmac.compare_digest(row.credential_fingerprint, credential_fingerprint(settings))
    ):
        return None
    expires_at = row.expires_at
    if moment - row.last_seen_at >= TOUCH_AFTER:
        row.last_seen_at = moment
        db.commit()
    return expires_at


def sign_out(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(OwnerSessionRow).where(OwnerSessionRow.token_hash == _digest(token)))
        db.commit()


def _header(scope: dict, name: bytes) -> str | None:
    """Return a header sent exactly once. A repeated header is treated as absent."""

    values = [value for key, value in scope.get("headers", []) if key.lower() == name]
    return values[0].decode("latin-1") if len(values) == 1 else None


def session_token(scope: dict) -> str | None:
    raw = _header(scope, b"cookie")
    if raw is None:
        return None
    try:
        morsel = SimpleCookie(raw).get(COOKIE_NAME)
    except CookieError:
        return None
    return morsel.value if morsel is not None else None


async def _refuse(send: Callable, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class OwnerAuthMiddleware:
    """Deny by default. Writes must also come from the configured origin."""

    def __init__(self, app: Callable, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    def _live(self, engine: Engine, token: str) -> bool:
        with Session(engine) as db:
            return session_expiry(db, self.settings, token) is not None

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            # There is no WebSocket route. Refuse the handshake instead of routing it.
            await send({"type": "websocket.close", "code": 1008})
            return

        method, path = scope["method"], scope["path"]
        if method not in SAFE_METHODS and _header(scope, b"origin") != self.settings.public_origin:
            await _refuse(send, 403, "This request did not come from the Veytrix site.")
            return
        if (method, path) not in OPEN_ROUTES:
            token = session_token(scope)
            if token is None:
                await _refuse(send, 401, "Sign in to continue.")
                return
            try:
                live = await run_in_threadpool(self._live, scope["app"].state.engine, token)
            except SQLAlchemyError as exc:
                logger.warning("session check failed", extra={"error_class": type(exc).__name__})
                await _refuse(send, 503, "Sign-in is unavailable because the database is down.")
                return
            if not live:
                await _refuse(send, 401, "Sign in to continue.")
                return

        async def private(message):
            if message["type"] == "http.response.start":
                headers = [
                    item
                    for item in message.get("headers", [])
                    if item[0].lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, private)
