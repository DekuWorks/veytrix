"""Validate an Apple owner subject locally, using an existing Veytrix owner login.

Run from a trusted local terminal after registering /auth/setup/apple with Apple:

    .venv/bin/python scripts/provision_apple_owner.py

Read VEYTRIX_PUBLIC_ORIGIN, VEYTRIX_APPLE_CLIENT_ID and
VEYTRIX_APPLE_CLIENT_SECRET from the local environment. Password, authenticator
code and callback URL are accepted only by hidden terminal prompts. Stdout
contains only a validated Apple subject; instructions go to stderr. This command
does not set environment variables online or persist provider/session tokens.
"""

from __future__ import annotations

import asyncio
import getpass
import hmac
import ipaddress
import logging
import os
import re
import secrets
import sys
import time
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import httpx2
from authlib.integrations.starlette_client import OAuth

ISSUER = "https://appleid.apple.com"
SETUP_PATH = "/auth/setup/apple"
SESSION_COOKIE = "__Host-veytrix_session"
SETUP_LIFETIME = 300.0
REQUEST_DEADLINE = 10.0
PROVIDER_DEADLINE = 20.0
LOGOUT_DEADLINE = 5.0
HELP = """Run in your trusted local terminal with no arguments:
  .venv/bin/python scripts/provision_apple_owner.py

Required local environment:
  VEYTRIX_PUBLIC_ORIGIN       Exact deployed HTTPS origin, without a trailing slash
  VEYTRIX_APPLE_CLIENT_ID     The registered website Services ID
  VEYTRIX_APPLE_CLIENT_SECRET Its client-secret JWT, supplied by your secret manager

Register <VEYTRIX_PUBLIC_ORIGIN>/auth/setup/apple as an Apple return URL first.
Password, authenticator code and returned URL are prompted for with echo disabled.
Stdout contains only the validated Apple sub. No online configuration is changed.
"""


class SetupError(Exception):
    """A safe, fixed message; never include a provider response or input value."""


@dataclass(frozen=True)
class Config:
    origin: str
    client_id: str
    client_secret: str = field(repr=False)

    @property
    def redirect_uri(self) -> str:
        return self.origin + SETUP_PATH


def read_config(env: Mapping[str, str]) -> Config:
    origin = env.get("VEYTRIX_PUBLIC_ORIGIN", "").strip()
    client_id = env.get("VEYTRIX_APPLE_CLIENT_ID", "").strip()
    client_secret = env.get("VEYTRIX_APPLE_CLIENT_SECRET", "").strip()
    try:
        parsed = urlsplit(origin)
        host = parsed.hostname or ""
        # Accessing port also rejects malformed/out-of-range port numbers.
        _ = parsed.port
        labels = host.split(".")
        domain = (
            len(labels) >= 2
            and len(host) <= 253
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels
            )
        )
        try:
            ipaddress.ip_address(host)
        except ValueError:
            is_address = False
        else:
            is_address = True
        origin_ok = (
            parsed.scheme == "https"
            and origin == f"https://{parsed.netloc}".lower()
            and len(origin) <= 2048
            and not parsed.username
            and not parsed.password
            and domain
            and not is_address
            and not host.endswith(".localhost")
        )
    except ValueError:
        origin_ok = False
    if not origin_ok:
        raise SetupError("Set VEYTRIX_PUBLIC_ORIGIN to the exact deployed HTTPS domain origin.")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,255}", client_id):
        raise SetupError("Set VEYTRIX_APPLE_CLIENT_ID to the registered website Services ID.")
    if len(client_secret) > 16384 or not re.fullmatch(
        r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", client_secret
    ):
        raise SetupError("Supply the Apple client-secret JWT in VEYTRIX_APPLE_CLIENT_SECRET.")
    return Config(origin, client_id, client_secret)


def read_hidden(prompt: str) -> str:
    # getpass otherwise falls back to an echoing stdin prompt on some terminals.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt, stream=sys.stderr)
        except (getpass.GetPassWarning, EOFError):
            raise SetupError("A local terminal with hidden input is required.") from None


def callback_code(config: Config, callback: str, expected_state: str) -> str:
    """Accept only this attempt's exact registered return URL, never a pasted token."""

    try:
        if (
            len(callback) > 8192
            or not callback.isascii()
            or any(ord(char) <= 32 or ord(char) == 127 for char in callback)
        ):
            raise ValueError
        parsed = urlsplit(callback)
        expected = urlsplit(config.redirect_uri)
        if (
            parsed.scheme != expected.scheme
            or parsed.netloc != expected.netloc
            or parsed.path != expected.path
            or parsed.fragment
        ):
            raise ValueError
        fields = parse_qs(
            parsed.query,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=4,
            errors="strict",
        )
        if set(fields) != {"code", "state"} or any(len(values) != 1 for values in fields.values()):
            raise ValueError
        state, code = fields["state"][0], fields["code"][0]
        if (
            not hmac.compare_digest(state.encode(), expected_state.encode())
            or not 1 <= len(code) <= 4096
            or not code.isascii()
            or any(ord(char) <= 32 or ord(char) == 127 for char in code)
        ):
            raise ValueError
        return code
    except (ValueError, UnicodeError):
        raise SetupError(
            "The returned URL is invalid, canceled, or belongs to another setup."
        ) from None


def owner_client(config: Config) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        base_url=config.origin,
        headers={"Origin": config.origin, "Accept": "application/json"},
        timeout=httpx2.Timeout(8.0, connect=3.0),
        follow_redirects=False,
        trust_env=False,
    )


def apple_client(config: Config):
    # Fixed endpoints and RS256 match Apple's published OIDC metadata. Authlib
    # performs the code exchange and signature/claim validation; no token decoding
    # or signing is implemented here. No scopes means Apple can return by query.
    return OAuth().register(
        "apple_owner_setup",
        client_id=config.client_id,
        client_secret=config.client_secret,
        issuer=ISSUER,
        authorize_url=ISSUER + "/auth/authorize",
        access_token_url=ISSUER + "/auth/token",
        jwks_uri=ISSUER + "/auth/keys",
        id_token_signing_alg_values_supported=["RS256"],
        client_kwargs={
            "token_endpoint_auth_method": "client_secret_post",
            "timeout": httpx2.Timeout(8.0, connect=3.0),
            "follow_redirects": False,
            "trust_env": False,
        },
    )


@contextmanager
def private_logging() -> Iterator[None]:
    # This is a standalone local command. Even inherited DEBUG logging must not
    # print HTTP bodies, cookies or provider tokens. Failures use fixed messages.
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


def require_owner(response: httpx2.Response) -> None:
    if response.status_code != 200:
        raise SetupError("The existing owner login could not be confirmed. Start again.")
    payload = response.json()
    if not isinstance(payload, dict) or (
        payload.get("auth") != "owner_session" or payload.get("signed_in") is not True
    ):
        raise SetupError("The existing owner login could not be confirmed. Start again.")


async def provision(
    config: Config,
    read_secret: Callable[[str], str] = read_hidden,
    announce: Callable[[str], None] = lambda message: print(message, file=sys.stderr),
) -> str:
    """Return a subject after both trusted identities are proved. Never save it."""

    with private_logging():
        async with owner_client(config) as owner:
            login_attempted = False
            try:
                password = read_secret("Existing Veytrix password (hidden): ")
                authenticator = read_secret("Current 6-digit authenticator code (hidden): ")
                try:
                    if not 1 <= len(password) <= 256 or not re.fullmatch(
                        r"[0-9]{6}", authenticator
                    ):
                        raise SetupError(
                            "Enter your existing password and a 6-digit authenticator code."
                        )
                    login_attempted = True
                    async with asyncio.timeout(REQUEST_DEADLINE):
                        response = await owner.post(
                            "/api/v1/auth/login", json={"password": password, "code": authenticator}
                        )
                    require_owner(response)
                    if not owner.cookies.get(SESSION_COOKIE):
                        raise SetupError("The owner session cookie was not received. Start again.")
                finally:
                    del password, authenticator

                remote = apple_client(config)
                state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                async with asyncio.timeout(PROVIDER_DEADLINE):
                    authorization = await remote.create_authorization_url(
                        config.redirect_uri,
                        state=state,
                        nonce=nonce,
                        response_type="code",
                        response_mode="query",
                    )
                authorization_url = authorization["url"]
                parsed = urlsplit(authorization_url)
                if (
                    parsed.scheme != "https"
                    or parsed.netloc != "appleid.apple.com"
                    or parsed.path != "/auth/authorize"
                    or parsed.fragment
                ):
                    raise SetupError("Apple authorization could not be prepared.")
                started = time.monotonic()
                announce(
                    "Owner access confirmed. Open this Apple authorization URL in your browser, "
                    "choose your own Apple account, and finish within five minutes:\n"
                    + authorization_url
                    + "\nOn the Veytrix setup page, copy the full address from the address bar. "
                    "Paste it only into the hidden prompt below, then close that browser tab."
                )
                callback = read_secret("Full Apple return URL (hidden): ")
                try:
                    if time.monotonic() - started >= SETUP_LIFETIME:
                        raise SetupError(
                            "This setup expired. Start again with a fresh authenticator code."
                        )
                    code = callback_code(config, callback, state)
                finally:
                    del callback
                try:
                    async with asyncio.timeout(PROVIDER_DEADLINE):
                        token = await remote.fetch_access_token(
                            redirect_uri=config.redirect_uri,
                            code=code,
                        )
                        claims = await remote.parse_id_token(
                            token,
                            nonce=nonce,
                            leeway=30,
                            claims_options={
                                "iss": {"essential": True, "value": ISSUER},
                                "sub": {"essential": True},
                                "aud": {"essential": True, "value": config.client_id},
                                "exp": {"essential": True},
                                "iat": {"essential": True},
                                "nonce": {"essential": True, "value": nonce},
                            },
                        )
                        del token
                finally:
                    del code
                subject = claims.get("sub") if claims else None
                if (
                    not isinstance(subject, str)
                    or not 1 <= len(subject) <= 255
                    or not subject.isascii()
                    or any(ord(char) <= 32 or ord(char) == 127 for char in subject)
                ):
                    raise SetupError("Apple did not return a valid subject for this Services ID.")
                async with asyncio.timeout(REQUEST_DEADLINE):
                    require_owner(await owner.get("/api/v1/auth/session"))
                if time.monotonic() - started >= SETUP_LIFETIME:
                    raise SetupError(
                        "This setup expired. Start again with a fresh authenticator code."
                    )
                return subject
            except SetupError:
                raise
            except Exception:
                # Library errors may include a URL, token response or credentials.
                raise SetupError(
                    "Setup could not be verified. Check your configuration and start again."
                ) from None
            finally:
                if login_attempted:
                    try:
                        async with asyncio.timeout(LOGOUT_DEADLINE):
                            await owner.post("/api/v1/auth/logout", json={})
                    except Exception:
                        # Best effort. This isolated session cookie is never persisted.
                        pass


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(HELP, file=sys.stderr)
        return 0
    if args:
        print("This command accepts no values on the command line. Use --help.", file=sys.stderr)
        return 1
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("Run this command in your trusted local terminal with hidden input.", file=sys.stderr)
        return 1
    try:
        config = read_config(os.environ)
        subject = asyncio.run(provision(config))
    except SetupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nSetup stopped. No online configuration was changed.", file=sys.stderr)
        return 1
    except Exception:
        print("Setup could not be completed. No online configuration was changed.", file=sys.stderr)
        return 1
    print(
        "The validated Apple subject follows. Save only this value as "
        "VEYTRIX_APPLE_OWNER_SUBJECT in the API's sealed configuration. "
        "Then verify normal Apple sign-in with your authenticator. "
        "This command has not changed the deployed configuration.",
        file=sys.stderr,
    )
    print(subject)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
