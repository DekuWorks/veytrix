"""Owner password hash and authenticator code. Standard library only.

`scripts/create_owner_login.py` uses this module on the owner's Mac, so it must
not import settings, the database, or a third-party package.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
from dataclasses import dataclass
from urllib.parse import quote, urlencode

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
_MAX_N = 2**17
_MAXMEM = 256 * 1024 * 1024
SALT_BYTES = 16
KEY_BYTES = 32
MIN_PASSWORD_LENGTH = 14
MAX_PASSWORD_LENGTH = 256
TOTP_SECRET_BYTES = 20
TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6
TOTP_ISSUER = "Veytrix"
TOTP_ACCOUNT = "owner"


class CredentialError(ValueError):
    """The stored login value is malformed. The message never contains the value."""


@dataclass(frozen=True)
class PasswordHash:
    n: int
    r: int
    p: int
    salt: bytes
    key: bytes


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CredentialError("The password hash is not valid base64.") from exc


def _derive(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=length
    )


def hash_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise CredentialError(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    salt = secrets.token_bytes(SALT_BYTES)
    key = _derive(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, KEY_BYTES)
    return f"scrypt:{SCRYPT_N}:{SCRYPT_R}:{SCRYPT_P}:{_encode(salt)}:{_encode(key)}"


def parse_password_hash(stored: str) -> PasswordHash:
    """Refuse a malformed or weakened hash rather than accept a cheap one."""

    parts = stored.strip().split(":")
    if len(parts) != 6 or parts[0] != "scrypt":
        raise CredentialError("The password hash is not in the expected format.")
    try:
        n, r, p = (int(part) for part in parts[1:4])
    except ValueError as exc:
        raise CredentialError("The password hash has invalid cost values.") from exc
    if n < SCRYPT_N or n > _MAX_N or n & (n - 1) or r != SCRYPT_R or p != SCRYPT_P:
        raise CredentialError("The password hash cost is outside the accepted range.")
    salt, key = _decode(parts[4]), _decode(parts[5])
    if len(salt) < SALT_BYTES or len(key) != KEY_BYTES:
        raise CredentialError("The password hash has the wrong length.")
    return PasswordHash(n=n, r=r, p=p, salt=salt, key=key)


def verify_password(password: str, stored: PasswordHash) -> bool:
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    candidate = _derive(password, stored.salt, stored.n, stored.r, stored.p, len(stored.key))
    return hmac.compare_digest(candidate, stored.key)


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(TOTP_SECRET_BYTES)).decode("ascii")


def parse_totp_secret(stored: str) -> bytes:
    try:
        raw = base64.b32decode(stored.strip().upper())
    except (binascii.Error, ValueError) as exc:
        raise CredentialError("The authenticator secret is not valid base32.") from exc
    if len(raw) < TOTP_SECRET_BYTES:
        raise CredentialError("The authenticator secret is too short.")
    return raw


def otpauth_uri(secret: str) -> str:
    """The address an authenticator app reads from a QR code. It contains the secret.

    SHA-1, six digits and 30 seconds are the format's defaults, so they are left out.
    """

    parse_totp_secret(secret)
    query = urlencode({"secret": secret.strip().upper(), "issuer": TOTP_ISSUER})
    return f"otpauth://totp/{quote(TOTP_ISSUER)}:{quote(TOTP_ACCOUNT)}?{query}"


def totp_code(secret: bytes, step: int) -> str:
    """RFC 6238 with SHA-1 and six digits, which every authenticator app supports."""

    digest = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def matching_step(secret: bytes, code: str, now: float) -> int | None:
    """Return the time step a code belongs to. One step either side is accepted."""

    if len(code) != TOTP_DIGITS or not code.isascii() or not code.isdigit():
        return None
    current = int(now) // TOTP_STEP_SECONDS
    found: int | None = None
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(totp_code(secret, step), code):
            found = step
    return found
