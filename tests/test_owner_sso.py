"""Real Postgres and Authlib validation; provider HTTP is an in-memory mock."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from hosted_helpers import ORIGIN, PASSWORD, hosted_settings, login_values
from veytrix_api import auth, oidc, phone_auth, phone_login
from veytrix_api.credentials import parse_totp_secret, totp_code
from veytrix_api.main import create_app
from veytrix_api.models import (
    LoginAttemptRow,
    OwnerSessionRow,
    OwnerSmsSendRow,
    OwnerSsoChallengeRow,
)

WRITE = {"Origin": ORIGIN}
LOGIN = auth.LOGIN_PATH
EMAIL = "owner@example.test"
GOOGLE_ID = "test-google-client"
APPLE_ID = "test-apple-services-id"
GOOGLE_SUB = "test-google-subject"
APPLE_SUB = "test-apple-subject"
SID = "VE" + "1" * 32
CONFIG = {
    "google_client_id": GOOGLE_ID,
    "google_client_secret": "test-google-secret",
    "google_owner_email": EMAIL,
    "apple_client_id": APPLE_ID,
    "apple_client_secret": "test-apple-client-secret-jwt",
    "apple_owner_subject": APPLE_SUB,
    "twilio_account_sid": "AC" + "1" * 32,
    "twilio_auth_token": "test-twilio-secret",
    "twilio_verify_service_sid": "VA" + "2" * 32,
    "owner_phone_e164": "+15555550123",
}


@pytest.fixture(scope="module")
def database_url() -> str:
    return scratch_database("veytrix_sso_test")


@pytest.fixture()
def app(database_url: str) -> Iterator:
    application = create_app(hosted_settings(**CONFIG))
    application.state.engine.dispose()
    application.state.engine = create_engine(database_url)
    with Session(application.state.engine) as db:
        for model in (LoginAttemptRow, OwnerSessionRow, OwnerSsoChallengeRow, OwnerSmsSendRow):
            db.execute(delete(model))
        db.commit()
    yield application
    application.state.engine.dispose()


@pytest.fixture()
def client(app) -> Iterator[TestClient]:
    with TestClient(app, base_url=ORIGIN) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def signing_key():
    return RSAKey.generate_key(2048, parameters={"kid": "provider-test-key"})


class ProviderServer:
    def __init__(self, key):
        self.key = key
        self.nonce = ""
        self.overrides = {}
        self.outage = False
        self.form = {}
        self.exchanges = 0

    def handle(self, request):
        host = request.url.host
        provider = "google" if host == "accounts.google.com" else "apple"
        issuer = oidc.ISSUERS[provider]
        if self.outage:
            raise httpx2.ConnectError("provider unavailable", request=request)
        if request.url.path == "/.well-known/openid-configuration":
            return httpx2.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": issuer + "/authorize",
                    "token_endpoint": issuer + "/token",
                    "jwks_uri": issuer + "/keys",
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "token_endpoint_auth_methods_supported": ["client_secret_post"],
                },
            )
        if request.url.path == "/keys":
            return httpx2.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        assert request.url.path == "/token"
        self.exchanges += 1
        self.form = parse_qs(request.content.decode())
        now = int(time.time())
        claims = {
            "iss": issuer,
            "aud": GOOGLE_ID if provider == "google" else APPLE_ID,
            "sub": GOOGLE_SUB if provider == "google" else APPLE_SUB,
            "iat": now,
            "exp": now + 300,
            "nonce": self.nonce,
            "email": EMAIL,
            "email_verified": True,
            **self.overrides,
        }
        token = jwt.encode({"alg": "RS256", "kid": "provider-test-key"}, claims, self.key)
        return httpx2.Response(
            200,
            json={
                "access_token": "provider-access-token-never-persisted",
                "refresh_token": "provider-refresh-token-never-persisted",
                "id_token": token,
                "token_type": "Bearer",
                "expires_in": 300,
            },
        )


@pytest.fixture()
def provider(signing_key):
    oidc._provider_client.cache_clear()
    server = ProviderServer(signing_key)
    for name, client_id, secret in (
        ("google", GOOGLE_ID, CONFIG["google_client_secret"]),
        ("apple", APPLE_ID, CONFIG["apple_client_secret"]),
    ):
        remote = oidc._provider_client(name, client_id, secret)
        remote.client_kwargs["transport"] = httpx2.MockTransport(server.handle)
        remote.client_kwargs["trust_env"] = False
    yield server
    oidc._provider_client.cache_clear()


def post(client, **payload):
    return client.post(LOGIN, json=payload, headers=WRITE)


def start(client, provider, name="google"):
    response = post(client, intent="sso_start", provider=name)
    assert response.status_code == 200, response.text
    query = parse_qs(urlparse(response.json()["authorization_url"]).query)
    provider.nonce = query["nonce"][0]
    return response, query


def callback(client, query, name="google"):
    return post(
        client,
        intent="sso_callback",
        provider=name,
        code="one-use-provider-code",
        state=query["state"][0],
    )


def totp() -> str:
    return totp_code(parse_totp_secret(login_values()[1]), int(time.time()) // 30)


def test_options_offer_only_fully_configured_methods(app, client):
    assert post(client, intent="options").json() == {
        "providers": ["google", "apple"],
        "phone_available": True,
    }
    app.state.settings = hosted_settings()
    assert post(client, intent="options").json() == {"providers": [], "phone_available": False}
    assert post(client, intent="sso_start", provider="google").status_code == 503
    assert post(client, intent="phone_start").status_code == 503


@pytest.mark.parametrize(
    "overrides",
    [
        {"google_owner_email": ""},
        {"google_owner_email": "owner one@example.test"},
        {"google_client_secret": ""},
        {"google_client_id": ""},
    ],
)
def test_partial_google_configuration_has_no_allowlist_fallback(overrides):
    assert not oidc.configured(hosted_settings(**{**CONFIG, **overrides}), "google")


def test_google_state_pkce_cookie_and_totp_are_all_required(app, client, provider, caplog):
    caplog.set_level(logging.DEBUG)
    response, query = start(client, provider)
    cookie = client.cookies[oidc.COOKIE_NAME]
    header = response.headers["set-cookie"]
    assert "Secure" in header and "HttpOnly" in header and "SameSite=lax" in header
    assert "Path=/" in header and "Domain" not in header and "Max-Age=300" in header
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [ORIGIN + "/auth/callback/google"]
    with Session(app.state.engine) as db:
        row = db.scalars(select(OwnerSsoChallengeRow)).one()
        verifier = row.code_verifier
        assert row.token_hash != cookie and row.state_hash != query["state"][0]
        assert verifier not in response.text
    assert client.get("/api/v1/auth/session").status_code == 401
    returned = callback(client, query)
    assert returned.status_code == 200, returned.text
    assert returned.json() == {"requires_authenticator": True}
    assert provider.form["code_verifier"] == [verifier]
    assert provider.form["redirect_uri"] == [ORIGIN + "/auth/callback/google"]
    assert client.cookies[oidc.COOKIE_NAME] != cookie
    assert auth.COOKIE_NAME not in client.cookies
    with Session(app.state.engine) as db:
        row = db.scalars(select(OwnerSsoChallengeRow)).one()
        assert row.stage == "totp" and row.subject == GOOGLE_SUB
        assert row.nonce is None and row.code_verifier is None and row.state_hash is None
    assert client.get("/api/v1/auth/session").status_code == 401
    signed_in = post(client, intent="sso_totp", code=totp())
    assert signed_in.status_code == 200 and signed_in.json()["signed_in"]
    assert auth.COOKIE_NAME in client.cookies and oidc.COOKIE_NAME not in client.cookies
    assert client.get("/api/v1/auth/session").status_code == 200
    with Session(app.state.engine) as db:
        assert db.scalar(select(OwnerSsoChallengeRow)) is None
    for secret in (verifier, "one-use-provider-code", "provider-access-token-never-persisted"):
        assert secret not in caplog.text


def test_apple_uses_no_scope_query_callback_and_exact_subject(client, provider):
    _, query = start(client, provider, "apple")
    assert "scope" not in query and "code_challenge" not in query
    assert query["response_mode"] == ["query"] and query["response_type"] == ["code"]
    assert query["redirect_uri"] == [ORIGIN + "/auth/callback/apple"]
    assert callback(client, query, "apple").status_code == 200
    assert "code_verifier" not in provider.form
    assert post(client, intent="sso_totp", code=totp()).status_code == 200


def test_apple_email_never_authorizes_an_unlisted_subject(client, provider):
    _, query = start(client, provider, "apple")
    provider.overrides = {"sub": "other-apple-subject", "email": EMAIL}
    assert callback(client, query, "apple").status_code == 401
    assert auth.COOKIE_NAME not in client.cookies


@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "someone-else@example.test"},
        {"email_verified": False},
        {"email_verified": "true"},
        {"iss": "https://wrong-issuer.example"},
        {"aud": "another-client"},
        {"nonce": "another-browser-nonce"},
        {"exp": 1},
        {"sub": ""},
    ],
)
def test_invalid_or_disallowed_provider_claims_fail_closed(client, provider, overrides):
    _, query = start(client, provider)
    provider.overrides = overrides
    refused = callback(client, query)
    assert refused.status_code == 401, refused.text
    assert auth.COOKIE_NAME not in client.cookies
    assert oidc.COOKIE_NAME not in client.cookies


def test_google_subject_and_email_must_both_match_when_both_are_configured(app, client, provider):
    app.state.settings.google_owner_subject = "a-different-owner-subject"
    _, query = start(client, provider)
    assert callback(client, query).status_code == 401


@pytest.mark.parametrize("change", ["state", "cookie", "expired", "credential", "provider"])
def test_invalid_state_never_contacts_token_endpoint(app, client, provider, change):
    _, query = start(client, provider)
    name = "google"
    if change == "state":
        query["state"] = ["wrong-state-that-is-long-enough"]
    elif change == "cookie":
        client.cookies.clear()
    elif change == "provider":
        name = "apple"
    else:
        with Session(app.state.engine) as db:
            row = db.scalars(select(OwnerSsoChallengeRow)).one()
            if change == "expired":
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            else:
                row.credential_fingerprint = "0" * 64
            db.commit()
    assert callback(client, query, name).status_code == 401
    assert provider.exchanges == 0 and auth.COOKIE_NAME not in client.cookies


def test_consumed_state_and_first_factor_cannot_be_replayed(app, client, provider):
    _, query = start(client, provider)
    old = client.cookies[oidc.COOKIE_NAME]
    assert callback(client, query).status_code == 200
    with TestClient(app, base_url=ORIGIN) as replay:
        replay.cookies.set(oidc.COOKIE_NAME, old)
        assert callback(replay, query).status_code == 401
    assert provider.exchanges == 1
    proof = client.cookies[oidc.COOKIE_NAME]
    assert post(client, intent="sso_totp", code=totp()).status_code == 200
    with TestClient(app, base_url=ORIGIN) as replay:
        replay.cookies.set(oidc.COOKIE_NAME, proof)
        assert post(replay, intent="sso_totp", code=totp()).status_code == 401


def test_provider_outage_consumes_state_without_issuing_session(client, provider):
    _, query = start(client, provider)
    provider.outage = True
    assert callback(client, query).status_code == 503
    assert auth.COOKIE_NAME not in client.cookies and oidc.COOKIE_NAME not in client.cookies
    assert callback(client, query).status_code == 401


def test_start_outage_preserves_password_login(client, provider):
    provider.outage = True
    assert post(client, intent="sso_start", provider="google").status_code == 503
    assert post(client, password=PASSWORD, code=totp()).status_code == 200


def test_callback_requires_the_existing_origin(client, provider):
    _, query = start(client, provider)
    body = {
        "intent": "sso_callback",
        "provider": "google",
        "code": "test-code",
        "state": query["state"][0],
    }
    assert (
        client.post(LOGIN, json=body, headers={"Origin": "https://accounts.google.com"}).status_code
        == 403
    )
    assert provider.exchanges == 0
    assert callback(client, query).status_code == 200
    assert auth.OPEN_ROUTES == frozenset({("GET", "/api/v1/health"), ("POST", LOGIN)})


@pytest.mark.parametrize(
    "body",
    [
        {"password": "do-not-echo-password", "code": "12"},
        {"intent": "sso_callback", "provider": "bad-provider", "code": "do-not-echo-code"},
        {"intent": "phone_verify", "code": "do-not-echo-sms"},
        {"intent": "phone_start", "phone": "do-not-echo-phone"},
    ],
)
def test_validation_never_reflects_secret_input(client, body):
    response = client.post(LOGIN, json=body, headers=WRITE)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid sign-in request."}
    assert "do-not-echo" not in response.text


@pytest.fixture()
def sms(monkeypatch):
    calls = {"sends": 0, "checks": 0, "approved": True, "outage": False}

    async def send(settings):
        calls["sends"] += 1
        if calls["outage"]:
            raise phone_login.PhoneLoginUnavailable
        return SID

    async def check(settings, *, verification_sid, code):
        calls["checks"] += 1
        assert verification_sid == SID
        if calls["outage"]:
            raise phone_login.PhoneLoginUnavailable
        return calls["approved"]

    monkeypatch.setattr(phone_login, "send_owner_code", send)
    monkeypatch.setattr(phone_login, "check_owner_code", check)
    return calls


def test_phone_needs_saved_browser_challenge_provider_approval_and_totp(app, client, sms):
    assert post(client, intent="phone_verify", code="123456").status_code == 401
    response = post(client, intent="phone_start")
    assert response.status_code == 200, response.text
    assert response.json() == {"requires_phone_code": True}
    assert CONFIG["owner_phone_e164"] not in response.text
    original = client.cookies[oidc.COOKIE_NAME]
    assert post(client, intent="sso_totp", code=totp()).status_code == 401
    # The rejected premature TOTP request cleared only the browser cookie.
    client.cookies.set(oidc.COOKIE_NAME, original, domain="veytrix.example", path="/")
    verified = post(client, intent="phone_verify", code="123456")
    assert verified.status_code == 200, verified.text
    assert verified.json() == {"requires_authenticator": True}
    assert auth.COOKIE_NAME not in client.cookies
    assert client.cookies[oidc.COOKIE_NAME] != original
    assert post(client, intent="sso_totp", code=totp()).status_code == 200
    assert sms["sends"] == 1 and sms["checks"] == 1
    with Session(app.state.engine) as db:
        assert db.scalar(select(OwnerSsoChallengeRow)) is None
        assert db.scalar(select(OwnerSmsSendRow)) is not None


def test_sms_send_cooldown_survives_cookie_reset_and_provider_outage(client, sms):
    sms["outage"] = True
    assert post(client, intent="phone_start").status_code == 503
    client.cookies.clear()
    assert post(client, intent="phone_start").status_code == 429
    assert sms["sends"] == 1


@pytest.mark.parametrize(
    "count,delta",
    [
        (phone_auth.MAX_SENDS_HOURLY, timedelta(minutes=5)),
        (phone_auth.MAX_SENDS_DAILY, timedelta(hours=2)),
    ],
)
def test_sms_send_budgets_are_global_and_durable(app, client, sms, count, delta):
    with Session(app.state.engine) as db:
        for _ in range(count):
            db.add(OwnerSmsSendRow(created_at=datetime.now(UTC) - delta))
        db.commit()
    assert post(client, intent="phone_start").status_code == 429
    assert sms["sends"] == 0


def test_sms_checks_are_bounded_and_do_not_issue_a_session(client, sms):
    sms["approved"] = False
    assert post(client, intent="phone_start").status_code == 200
    for _ in range(phone_auth.MAX_CHECKS):
        assert post(client, intent="phone_verify", code="000000").status_code == 401
    assert post(client, intent="phone_verify", code="000000").status_code == 401
    assert sms["checks"] == phone_auth.MAX_CHECKS
    assert auth.COOKIE_NAME not in client.cookies
