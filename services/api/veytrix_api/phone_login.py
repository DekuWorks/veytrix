"""Bounded Twilio Verify transport for the owner's saved phone number.

This module only starts and checks provider-managed verifications. The caller
must enforce durable send/check limits and bind the returned SID to its login
challenge before calling it. An approved SMS never creates a Veytrix session:
the existing authenticator step remains required.

No caller-supplied recipient, message, verification code generator, fallback
provider, redirect, or automatic retry is supported.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx2

if TYPE_CHECKING:
    from veytrix_api.settings import Settings

BASE_URL = "https://verify.twilio.com/v2/Services"
TOTAL_TIMEOUT_SECONDS = 10
REQUEST_TIMEOUT = httpx2.Timeout(8.0, connect=3.0)
ACCOUNT_SID = re.compile(r"AC[0-9a-fA-F]{32}")
SERVICE_SID = re.compile(r"VA[0-9a-fA-F]{32}")
VERIFICATION_SID = re.compile(r"VE[0-9a-fA-F]{32}")
E164 = re.compile(r"\+[1-9][0-9]{1,14}")
CODE = re.compile(r"[0-9]{4,10}")
STATUSES = frozenset(
    {"pending", "approved", "canceled", "max_attempts_reached", "deleted", "failed", "expired"}
)


class PhoneLoginUnavailable(Exception):
    """No usable response was received; no identity proof may be issued."""

    def __init__(self) -> None:
        super().__init__("Phone sign-in is temporarily unavailable.")


class PhoneLoginThrottled(Exception):
    """Twilio refused a request because its rate or attempt limit was reached."""

    def __init__(self) -> None:
        super().__init__("Phone sign-in is temporarily rate limited.")


@dataclass(frozen=True, repr=False)
class _Credentials:
    account_sid: str
    auth_token: str
    service_sid: str
    owner_phone: str


def _credentials(settings: Settings) -> _Credentials | None:
    account = settings.twilio_account_sid.strip()
    service = settings.twilio_verify_service_sid.strip()
    token = settings.twilio_auth_token.get_secret_value().strip()
    phone = settings.owner_phone_e164.get_secret_value().strip()
    if not (
        settings.hosted
        and ACCOUNT_SID.fullmatch(account)
        and SERVICE_SID.fullmatch(service)
        and E164.fullmatch(phone)
        and 1 <= len(token) <= 1024
        and all("!" <= character <= "~" for character in token)
    ):
        return None
    return _Credentials(account, token, service, phone)


def configured(settings: Settings) -> bool:
    """Only complete, syntactically valid hosted configuration enables the method."""

    return _credentials(settings) is not None


async def _post(
    credentials: _Credentials,
    resource: str,
    payload: dict[str, str],
    *,
    missing_is_refused: bool = False,
) -> dict | None:
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_SECONDS):
            async with httpx2.AsyncClient(
                auth=(credentials.account_sid, credentials.auth_token),
                timeout=REQUEST_TIMEOUT,
                follow_redirects=False,
                headers={"Accept": "application/json"},
            ) as client:
                response = await client.post(
                    f"{BASE_URL}/{credentials.service_sid}/{resource}", data=payload
                )
    except (httpx2.HTTPError, TimeoutError):
        raise PhoneLoginUnavailable from None
    if response.status_code == 429:
        raise PhoneLoginThrottled
    # Verify removes a verification after approval, expiry, or exhausted checks.
    if response.status_code == 404 and missing_is_refused:
        return None
    if response.status_code not in {200, 201}:
        raise PhoneLoginUnavailable
    try:
        body = response.json()
    except ValueError:
        raise PhoneLoginUnavailable from None
    if not isinstance(body, dict):
        raise PhoneLoginUnavailable
    return body


def _matches_owner(body: dict, credentials: _Credentials, sid: str) -> bool:
    return (
        body.get("sid") == sid
        and body.get("service_sid") == credentials.service_sid
        and body.get("account_sid") == credentials.account_sid
        and body.get("to") == credentials.owner_phone
        and body.get("channel") == "sms"
    )


async def send_owner_code(settings: Settings) -> str:
    """Send to the server-owned destination once, returning only the provider SID.

    Reserve the durable send budget before invoking this function. Timeouts are
    ambiguous delivery outcomes and must not automatically start another send.
    """

    credentials = _credentials(settings)
    if credentials is None:
        raise PhoneLoginUnavailable
    body = await _post(
        credentials, "Verifications", {"To": credentials.owner_phone, "Channel": "sms"}
    )
    sid = body.get("sid") if body is not None else None
    if (
        not isinstance(sid, str)
        or not VERIFICATION_SID.fullmatch(sid)
        or body is None
        or not _matches_owner(body, credentials, sid)
        or body.get("status") != "pending"
    ):
        raise PhoneLoginUnavailable
    return sid


async def check_owner_code(settings: Settings, *, verification_sid: str, code: str) -> bool:
    """Check the SID stored in the browser-bound challenge, never a caller's SID.

    Consume a durable check attempt before invoking this function. Only an
    approved response for the configured owner may advance to authenticator
    verification. The provider's legacy ``valid`` flag is deliberately ignored.
    """

    credentials = _credentials(settings)
    if credentials is None:
        raise PhoneLoginUnavailable
    if not VERIFICATION_SID.fullmatch(verification_sid) or not CODE.fullmatch(code):
        return False
    body = await _post(
        credentials,
        "VerificationCheck",
        {"VerificationSid": verification_sid, "Code": code},
        missing_is_refused=True,
    )
    if body is None:
        return False
    status = body.get("status")
    if (
        not _matches_owner(body, credentials, verification_sid)
        or not isinstance(status, str)
        or status not in STATUSES
    ):
        raise PhoneLoginUnavailable
    return status == "approved"
