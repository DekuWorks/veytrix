"""Owner-only Google and Apple sign-in using Authlib's OpenID Connect validation.

The provider proves the first factor; the existing authenticator remains the
second factor. Only opaque, five-minute browser cookies reach the browser.
Authorization codes, provider tokens, and PKCE verifiers are never logged.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

import httpx2
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.starlette_client import OAuth
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from veytrix_api import auth
from veytrix_api.models import OwnerSsoChallengeRow
from veytrix_api.settings import Settings

Provider = Literal["google", "apple"]
ProofProvider = Literal["google", "apple", "phone"]
PROVIDERS: tuple[Provider, ...] = ("google", "apple")
COOKIE_NAME = "__Host-veytrix_sso"
LIFETIME = timedelta(minutes=5)
UPSTREAM_TIMEOUT = 8.0
FLOW_TIMEOUT = 20.0
MAX_PENDING = 100
SSO_LOCK = 0x5645595353

ISSUERS = {"google": "https://accounts.google.com", "apple": "https://appleid.apple.com"}
AUTHORIZATION_HOSTS = {"google": "accounts.google.com", "apple": "appleid.apple.com"}


class SsoUnavailable(Exception):
    """The provider is unconfigured or cannot be reached. Password login is unaffected."""


class SsoRefused(Exception):
    """An expired, mismatched, or disallowed provider login."""


@dataclass(frozen=True)
class Challenge:
    provider: ProofProvider
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    fingerprint: str = field(repr=False)
    expires_at: datetime


def configured(settings: Settings, provider: Provider) -> bool:
    """Incomplete configuration never falls back to allowing a different identity."""

    if not settings.hosted or not settings.public_origin.startswith("https://"):
        return False
    if provider == "google":
        email = settings.google_owner_email.strip()
        subject = settings.google_owner_subject.strip()
        if email and (email.count("@") != 1 or any(char.isspace() for char in email)):
            return False
        return bool(
            settings.google_client_id.strip()
            and settings.google_client_secret.get_secret_value().strip()
            and (email or subject)
            and len(subject) <= 255
        )
    return bool(
        settings.apple_client_id.strip()
        and settings.apple_client_secret.get_secret_value().strip()
        and settings.apple_owner_subject.strip()
        and len(settings.apple_owner_subject.strip()) <= 255
    )


def available_providers(settings: Settings) -> list[Provider]:
    return [provider for provider in PROVIDERS if configured(settings, provider)]


def callback_uri(settings: Settings, provider: Provider) -> str:
    return f"{settings.public_origin}/auth/callback/{provider}"


@lru_cache(maxsize=4)
def _provider_client(provider: Provider, client_id: str, client_secret: str):
    # Authlib's debug authorization helper includes the PKCE verifier. Keep that
    # library logger above DEBUG even when application diagnostics are enabled.
    logging.getLogger("authlib").setLevel(logging.WARNING)
    logging.getLogger("authlib.integrations.base_client.sync_app").setLevel(logging.WARNING)
    oauth = OAuth()
    kwargs: dict[str, object] = {
        "token_endpoint_auth_method": "client_secret_post",
        "timeout": UPSTREAM_TIMEOUT,
        "follow_redirects": False,
    }
    if provider == "google":
        kwargs.update(scope="openid email", code_challenge_method="S256")
    # Apple permits query-mode code callbacks only without name/email scopes.
    # Its official discovery document does not advertise PKCE. The exact Apple
    # subject, nonce, state, confidential client, and local TOTP are mandatory.
    return oauth.register(
        provider,
        client_id=client_id,
        client_secret=client_secret,
        issuer=ISSUERS[provider],
        server_metadata_url=f"{ISSUERS[provider]}/.well-known/openid-configuration",
        id_token_signed_response_alg="RS256",
        client_kwargs=kwargs,
    )


def _client(settings: Settings, provider: Provider):
    if not configured(settings, provider):
        raise SsoUnavailable
    if provider == "google":
        return _provider_client(
            provider,
            settings.google_client_id.strip(),
            settings.google_client_secret.get_secret_value().strip(),
        )
    return _provider_client(
        provider,
        settings.apple_client_id.strip(),
        settings.apple_client_secret.get_secret_value().strip(),
    )


def _store_start(
    db: Session,
    settings: Settings,
    provider: Provider,
    old_cookie: str | None,
    state: str,
    nonce: str,
    verifier: str,
) -> str:
    now = datetime.now(UTC)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SSO_LOCK})
    db.execute(delete(OwnerSsoChallengeRow).where(OwnerSsoChallengeRow.expires_at <= now))
    if old_cookie and len(old_cookie) <= 128:
        db.execute(
            delete(OwnerSsoChallengeRow).where(
                OwnerSsoChallengeRow.token_hash == auth._digest(old_cookie)
            )
        )
    if (db.scalar(select(func.count()).select_from(OwnerSsoChallengeRow)) or 0) >= MAX_PENDING:
        db.rollback()
        raise SsoUnavailable
    cookie = secrets.token_urlsafe(32)
    db.add(
        OwnerSsoChallengeRow(
            token_hash=auth._digest(cookie),
            provider=provider,
            stage="authorize",
            state_hash=auth._digest(state),
            nonce=nonce,
            code_verifier=verifier,
            subject=None,
            credential_fingerprint=auth.credential_fingerprint(settings),
            created_at=now,
            expires_at=now + LIFETIME,
        )
    )
    db.commit()
    return cookie


async def start(
    db: Session, settings: Settings, provider: Provider, old_cookie: str | None
) -> tuple[str, str]:
    """Return an allowlisted authorization URL and a new opaque browser cookie."""

    remote = _client(settings, provider)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48) if provider == "google" else ""
    params = {"state": state, "nonce": nonce, "response_type": "code"}
    if provider == "google":
        params.update(code_verifier=verifier, prompt="select_account")
    else:
        params["response_mode"] = "query"
    try:
        async with asyncio.timeout(FLOW_TIMEOUT):
            authorization = await remote.create_authorization_url(
                callback_uri(settings, provider), **params
            )
        url = str(authorization["url"])
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != AUTHORIZATION_HOSTS[provider]:
            raise SsoUnavailable
    except (httpx2.HTTPError, TimeoutError, AuthlibBaseError, ValueError, KeyError):
        raise SsoUnavailable from None
    cookie = await run_in_threadpool(
        _store_start, db, settings, provider, old_cookie, state, nonce, verifier
    )
    return url, cookie


def _consume_start(
    db: Session, settings: Settings, provider: Provider, cookie: str | None, state: str
) -> Challenge:
    if not cookie or len(cookie) > 128:
        raise SsoRefused
    row = db.scalar(
        select(OwnerSsoChallengeRow)
        .where(OwnerSsoChallengeRow.token_hash == auth._digest(cookie))
        .with_for_update()
    )
    if row is None:
        db.rollback()
        raise SsoRefused
    valid = (
        row.provider == provider
        and row.stage == "authorize"
        and row.expires_at > datetime.now(UTC)
        and row.state_hash is not None
        and row.nonce is not None
        and row.code_verifier is not None
        and hmac.compare_digest(row.state_hash, auth._digest(state))
        and hmac.compare_digest(row.credential_fingerprint, auth.credential_fingerprint(settings))
    )
    challenge = Challenge(
        provider=provider,
        nonce=row.nonce or "",
        verifier=row.code_verifier or "",
        fingerprint=row.credential_fingerprint,
        expires_at=row.expires_at,
    )
    # Consume before an upstream request. Parallel callbacks and a used state
    # therefore cannot exchange the same code or create two identity proofs.
    db.delete(row)
    db.commit()
    if not valid:
        raise SsoRefused
    return challenge


def owner_subject(settings: Settings, provider: Provider, claims: dict) -> str:
    """Accept only the configured owner after Authlib has validated the ID token."""

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise SsoRefused
    if provider == "apple":
        expected = settings.apple_owner_subject.strip()
        if not expected or not hmac.compare_digest(subject, expected):
            raise SsoRefused
        return subject
    email = settings.google_owner_email.strip().casefold()
    expected = settings.google_owner_subject.strip()
    if not email and not expected:
        raise SsoRefused
    if expected and not hmac.compare_digest(subject, expected):
        raise SsoRefused
    if email:
        actual = claims.get("email")
        if (
            claims.get("email_verified") is not True
            or not isinstance(actual, str)
            or not hmac.compare_digest(actual.casefold().encode(), email.encode())
        ):
            raise SsoRefused
    return subject


def _store_identity(db: Session, settings: Settings, challenge: Challenge, subject: str) -> str:
    now = datetime.now(UTC)
    if challenge.expires_at <= now or not hmac.compare_digest(
        challenge.fingerprint, auth.credential_fingerprint(settings)
    ):
        raise SsoRefused
    cookie = secrets.token_urlsafe(32)
    db.add(
        OwnerSsoChallengeRow(
            token_hash=auth._digest(cookie),
            provider=challenge.provider,
            stage="totp",
            state_hash=None,
            nonce=None,
            code_verifier=None,
            subject=subject,
            credential_fingerprint=challenge.fingerprint,
            created_at=now,
            expires_at=challenge.expires_at,
        )
    )
    db.commit()
    return cookie


async def callback(
    db: Session,
    settings: Settings,
    provider: Provider,
    *,
    cookie: str | None,
    code: str,
    state: str,
) -> str:
    """Consume one browser-bound callback, validate the provider, rotate the proof."""

    remote = _client(settings, provider)
    challenge = await run_in_threadpool(_consume_start, db, settings, provider, cookie, state)
    params = {"code": code}
    if provider == "google":
        params["code_verifier"] = challenge.verifier
    try:
        async with asyncio.timeout(FLOW_TIMEOUT):
            token = await remote.fetch_access_token(
                redirect_uri=callback_uri(settings, provider), **params
            )
            claims = await remote.parse_id_token(
                token,
                nonce=challenge.nonce,
                leeway=30,
                claims_options={
                    "iss": {"essential": True, "value": ISSUERS[provider]},
                    "sub": {"essential": True},
                    "aud": {"essential": True},
                    "exp": {"essential": True},
                    "iat": {"essential": True},
                    "nonce": {"essential": True, "value": challenge.nonce},
                },
            )
        if claims is None:
            raise SsoRefused
        subject = owner_subject(settings, provider, claims)
    except (httpx2.HTTPError, TimeoutError):
        raise SsoUnavailable from None
    except (AuthlibBaseError, ValueError, TypeError, KeyError):
        raise SsoRefused from None
    # Nothing from the provider's access/refresh/ID tokens is persisted or returned.
    return await run_in_threadpool(_store_identity, db, settings, challenge, subject)


def discard(db: Session, cookie: str | None) -> None:
    if cookie and len(cookie) <= 128:
        db.execute(
            delete(OwnerSsoChallengeRow).where(
                OwnerSsoChallengeRow.token_hash == auth._digest(cookie)
            )
        )
        db.commit()
