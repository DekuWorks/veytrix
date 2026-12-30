"""Private setup command: real Authlib validation with in-memory HTTP only."""

from __future__ import annotations

import asyncio
import getpass
import json
import logging
import sys
import time
import warnings
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
import pytest
from joserfc import jwt
from joserfc.jwk import RSAKey

import provision_apple_owner as script

ORIGIN = "https://veytrix.example.test"
CLIENT_ID = "com.example.veytrix.web"
CLIENT_SECRET = "test-header.test-payload.test-signature"
PASSWORD = "throwaway local owner password"
TOTP = "123456"
CODE = "one-use-test-code-never-printed"
SUBJECT = "001234.validated-owner-subject"
COOKIE = "isolated-owner-session-never-printed"
ACCESS = "apple-access-token-never-printed"
REFRESH = "apple-refresh-token-never-printed"
ENV = {
    "VEYTRIX_PUBLIC_ORIGIN": ORIGIN,
    "VEYTRIX_APPLE_CLIENT_ID": CLIENT_ID,
    "VEYTRIX_APPLE_CLIENT_SECRET": CLIENT_SECRET,
}


@pytest.fixture(scope="module")
def key():
    return RSAKey.generate_key(2048, parameters={"kid": "setup-test-key"})


class Endpoints:
    def __init__(self, key):
        self.key = key
        self.signing_key = key
        self.calls: list[tuple[str, str]] = []
        self.messages: list[str] = []
        self.prompts: list[str] = []
        self.nonce = ""
        self.state = ""
        self.callback = None
        self.login_status = 200
        self.session_status = 200
        self.login_kind = "owner_session"
        self.session_kind = "owner_session"
        self.login_signed_in = True
        self.session_signed_in = True
        self.cookie = True
        self.provider_status = 200
        self.claims = {}
        self.remove_claims: set[str] = set()
        self.token_fields = {}
        self.provider_form = {}
        self.fail_path = ""
        self.authenticated = False
        self.logout_failed = False
        self.read_error = None

    def handle(self, request):
        self.calls.append((request.url.host, request.url.path))
        # Even inherited debug/warning logging must not expose request bodies.
        logging.getLogger("httpx2").warning("test request body: %r", request.content)
        if request.url.path == self.fail_path:
            raise httpx2.ConnectError("private provider response " + CODE, request=request)
        if request.url.host == urlsplit(ORIGIN).hostname:
            assert request.headers["Origin"] == ORIGIN
            if request.url.path == "/api/v1/auth/login":
                assert request.method == "POST"
                assert json.loads(request.content) == {"password": PASSWORD, "code": TOTP}
                self.authenticated = self.login_status == 200
                headers = (
                    {"set-cookie": f"{script.SESSION_COOKIE}={COOKIE}; Secure; HttpOnly; Path=/"}
                    if self.cookie
                    else {}
                )
                return httpx2.Response(
                    self.login_status,
                    headers=headers,
                    json={
                        "auth": self.login_kind,
                        "signed_in": self.login_signed_in,
                    },
                )
            if request.url.path == "/api/v1/auth/session":
                assert request.method == "GET"
                assert COOKIE in request.headers["cookie"]
                return httpx2.Response(
                    self.session_status,
                    json={
                        "auth": self.session_kind,
                        "signed_in": self.session_signed_in,
                    },
                )
            assert request.url.path == "/api/v1/auth/logout"
            assert request.method == "POST"
            if self.logout_failed:
                raise httpx2.ConnectError("logout unavailable", request=request)
            self.authenticated = False
            return httpx2.Response(200, json={"auth": "owner_session", "signed_in": False})
        assert request.url.host == "appleid.apple.com"
        assert self.authenticated, "The owner must be authenticated before any Apple request"
        if request.url.path == "/auth/keys":
            return httpx2.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        assert request.url.path == "/auth/token"
        assert request.method == "POST"
        self.provider_form = parse_qs(request.content.decode())
        if self.provider_status != 200:
            return httpx2.Response(
                self.provider_status,
                json={"error": CODE},
                headers={
                    "location": "https://another.example.test/collect",
                },
            )
        now = int(time.time())
        claims = {
            "iss": script.ISSUER,
            "aud": CLIENT_ID,
            "sub": SUBJECT,
            "iat": now,
            "exp": now + 300,
            "nonce": self.nonce,
            **self.claims,
        }
        for name in self.remove_claims:
            del claims[name]
        encoded = jwt.encode({"alg": "RS256", "kid": "setup-test-key"}, claims, self.signing_key)
        return httpx2.Response(
            200,
            json={
                "access_token": ACCESS,
                "refresh_token": REFRESH,
                "id_token": encoded,
                "token_type": "Bearer",
                "expires_in": 300,
                **self.token_fields,
            },
        )

    def announce(self, message):
        self.messages.append(message)
        url = next(line for line in message.splitlines() if line.startswith("https://"))
        fields = parse_qs(urlsplit(url).query)
        self.nonce, self.state = fields["nonce"][0], fields["state"][0]
        assert fields == {
            "client_id": [CLIENT_ID],
            "redirect_uri": [ORIGIN + script.SETUP_PATH],
            "state": [self.state],
            "nonce": [self.nonce],
            "response_type": ["code"],
            "response_mode": ["query"],
        }

    def read_secret(self, prompt):
        self.prompts.append(prompt)
        if "password" in prompt:
            return PASSWORD
        if "authenticator" in prompt:
            return TOTP
        if self.read_error:
            raise self.read_error
        if self.callback is not None:
            return self.callback(self.state)
        return ORIGIN + script.SETUP_PATH + "?" + urlencode({"code": CODE, "state": self.state})

    def count(self, path):
        return sum(called == path for _, called in self.calls)


@pytest.fixture()
def endpoints(monkeypatch, key):
    server = Endpoints(key)
    original_owner = script.owner_client
    original_apple = script.apple_client

    def owner(config):
        client = original_owner(config)
        # No real connections: replace transport before the context is entered.
        client._transport = httpx2.MockTransport(server.handle)
        return client

    def apple(config):
        client = original_apple(config)
        client.client_kwargs["transport"] = httpx2.MockTransport(server.handle)
        return client

    monkeypatch.setattr(script, "owner_client", owner)
    monkeypatch.setattr(script, "apple_client", apple)
    return server


def run(server):
    return asyncio.run(
        script.provision(
            script.read_config(ENV),
            read_secret=server.read_secret,
            announce=server.announce,
        )
    )


def test_validates_with_real_authlib_rechecks_owner_and_logs_out(endpoints, caplog):
    caplog.set_level(logging.DEBUG)
    assert run(endpoints) == SUBJECT
    assert endpoints.provider_form == {
        "client_id": [CLIENT_ID],
        "client_secret": [CLIENT_SECRET],
        "code": [CODE],
        "grant_type": ["authorization_code"],
        "redirect_uri": [ORIGIN + script.SETUP_PATH],
    }
    assert endpoints.calls == [
        ("veytrix.example.test", "/api/v1/auth/login"),
        ("appleid.apple.com", "/auth/token"),
        ("appleid.apple.com", "/auth/keys"),
        ("veytrix.example.test", "/api/v1/auth/session"),
        ("veytrix.example.test", "/api/v1/auth/logout"),
    ]
    assert endpoints.authenticated is False
    assert len(endpoints.prompts) == 3
    emitted = " ".join(endpoints.messages) + caplog.text
    for secret in (PASSWORD, TOTP, CODE, CLIENT_SECRET, COOKIE, ACCESS, REFRESH, SUBJECT):
        assert secret not in emitted


@pytest.mark.parametrize(
    "value",
    [
        "http://veytrix.example.test",
        "https://127.0.0.1",
        "https://localhost",
        "https://app.localhost",
        urlsplit(ORIGIN)
        ._replace(netloc="test-owner:throwaway@" + urlsplit(ORIGIN).netloc)
        .geturl(),
        ORIGIN + "/",
        ORIGIN + "/path",
        ORIGIN + "?query",
        ORIGIN + "#hash",
        "https://VEYTRIX.example.test",
        ORIGIN + ":99999",
        "https://invalid_domain.test",
    ],
)
def test_origin_is_exact_https_domain_only(value):
    with pytest.raises(script.SetupError, match="HTTPS domain"):
        script.read_config({**ENV, "VEYTRIX_PUBLIC_ORIGIN": value})


@pytest.mark.parametrize(
    "name,value",
    [
        ("VEYTRIX_APPLE_CLIENT_ID", ""),
        ("VEYTRIX_APPLE_CLIENT_ID", "id\nleak"),
        ("VEYTRIX_APPLE_CLIENT_SECRET", ""),
        ("VEYTRIX_APPLE_CLIENT_SECRET", "not-a-jwt"),
    ],
)
def test_config_requires_service_id_and_supplied_jwt_without_echoing(name, value):
    with pytest.raises(script.SetupError) as caught:
        script.read_config({**ENV, name: value})
    assert CLIENT_SECRET not in str(caught.value)
    assert CLIENT_SECRET not in repr(script.read_config(ENV))


@pytest.mark.parametrize(
    "changes",
    [
        {"login_status": 401},
        {"login_status": 302},
        {"login_kind": "not_configured"},
        {"login_signed_in": False},
        {"login_signed_in": "true"},
        {"cookie": False},
    ],
)
def test_no_apple_request_without_authenticated_owner(endpoints, changes):
    for key, value in changes.items():
        setattr(endpoints, key, value)
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/auth/token") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1
    assert endpoints.messages == []


@pytest.mark.parametrize(
    "callback",
    [
        lambda state: (
            "https://other.example.test"
            + script.SETUP_PATH
            + "?"
            + urlencode({"code": CODE, "state": state})
        ),
        lambda state: ORIGIN + "/auth/callback/apple?" + urlencode({"code": CODE, "state": state}),
        lambda state: (
            ORIGIN + script.SETUP_PATH + "?" + urlencode({"code": CODE, "state": "wrong-state"})
        ),
        lambda state: (
            ORIGIN
            + script.SETUP_PATH
            + "?"
            + urlencode({"code": CODE, "state": state})
            + "&state="
            + state
        ),
        lambda state: (
            ORIGIN
            + script.SETUP_PATH
            + "?"
            + urlencode({"code": CODE, "state": state})
            + "&code=second"
        ),
        lambda state: (
            ORIGIN
            + script.SETUP_PATH
            + "?"
            + urlencode({"code": CODE, "state": state})
            + "#ignored"
        ),
        lambda state: (
            ORIGIN
            + script.SETUP_PATH
            + "?"
            + urlencode({"code": CODE, "state": state, "id_token": "untrusted"})
        ),
        lambda state: (
            ORIGIN
            + script.SETUP_PATH
            + "?"
            + urlencode({"error": "user_cancelled_authorize", "state": state})
        ),
        lambda state: ORIGIN + script.SETUP_PATH + "?" + urlencode({"code": "", "state": state}),
        lambda state: (
            ORIGIN + script.SETUP_PATH + "?" + urlencode({"code": "x" * 4097, "state": state})
        ),
        lambda state: (
            ORIGIN + script.SETUP_PATH + "?" + urlencode({"code": "code\nsecret", "state": state})
        ),
        lambda state: (
            ORIGIN + script.SETUP_PATH + "?" + urlencode({"code": CODE, "state": state}) + "\n"
        ),
    ],
)
def test_wrong_or_ambiguous_callback_is_refused_before_exchange(endpoints, callback):
    endpoints.callback = callback
    with pytest.raises(script.SetupError, match="returned URL"):
        run(endpoints)
    assert endpoints.count("/auth/token") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://other.example.test"},
        {"aud": "another-services-id"},
        {"nonce": "different-session"},
        {"exp": 1},
        {"iat": 9999999999},
        {"sub": ""},
        {"sub": "x" * 256},
        {"sub": "subject\ncontrol"},
        {"sub": "non-ascii-é"},
    ],
)
def test_invalid_identity_never_yields_a_subject(endpoints, claims):
    endpoints.claims = claims
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/api/v1/auth/session") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1


@pytest.mark.parametrize("missing", ["iss", "aud", "sub", "nonce", "exp", "iat"])
def test_required_claims_are_enforced_by_authlib(endpoints, missing):
    endpoints.remove_claims.add(missing)
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/api/v1/auth/session") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_invalid_signature_is_refused(endpoints):
    endpoints.signing_key = RSAKey.generate_key(2048, parameters={"kid": "setup-test-key"})
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/api/v1/auth/session") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"session_status": 401},
        {"session_status": 503},
        {"session_signed_in": False},
        {"session_kind": "not_configured"},
    ],
)
def test_owner_session_must_still_be_valid_after_apple(endpoints, changes):
    for key, value in changes.items():
        setattr(endpoints, key, value)
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/auth/token") == 1
    assert endpoints.count("/api/v1/auth/logout") == 1


@pytest.mark.parametrize("status", [302, 400, 429, 503])
def test_provider_errors_do_not_redirect_retry_or_echo(endpoints, status):
    endpoints.provider_status = status
    with pytest.raises(script.SetupError) as caught:
        run(endpoints)
    assert CODE not in str(caught.value)
    assert endpoints.count("/auth/token") == 1
    assert endpoints.count("/api/v1/auth/logout") == 1
    assert all(host != "another.example.test" for host, _ in endpoints.calls)


@pytest.mark.parametrize(
    "path", ["/api/v1/auth/login", "/auth/token", "/auth/keys", "/api/v1/auth/session"]
)
def test_network_failure_uses_generic_error_and_attempts_logout(endpoints, path):
    endpoints.fail_path = path
    with pytest.raises(script.SetupError) as caught:
        run(endpoints)
    assert CODE not in str(caught.value)
    assert endpoints.count(path) == 1
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_lost_logout_does_not_replace_a_validated_result(endpoints):
    endpoints.logout_failed = True
    assert run(endpoints) == SUBJECT
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_expired_setup_is_refused_before_exchange(endpoints, monkeypatch):
    clock = iter([0.0, 301.0])
    monkeypatch.setattr(script, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(script.SetupError, match="expired"):
        run(endpoints)
    assert endpoints.count("/auth/token") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_setup_expiring_during_validation_does_not_output_subject(endpoints, monkeypatch):
    clock = iter([0.0, 1.0, 301.0])
    monkeypatch.setattr(script, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(script.SetupError, match="expired"):
        run(endpoints)
    assert endpoints.count("/auth/token") == 1
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_canceling_hidden_callback_logs_out(endpoints):
    endpoints.read_error = EOFError()
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/auth/token") == 0
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_owner_request_deadline_is_enforced(endpoints, monkeypatch):
    original = script.owner_client

    def client(config):
        instance = original(config)

        async def stalled(request):
            if request.url.path == "/api/v1/auth/login":
                await asyncio.Future()
            return endpoints.handle(request)

        instance._transport = httpx2.MockTransport(stalled)
        return instance

    monkeypatch.setattr(script, "owner_client", client)
    monkeypatch.setattr(script, "REQUEST_DEADLINE", 0.01)
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_provider_request_deadline_is_enforced(endpoints, monkeypatch):
    original = script.apple_client

    def client(config):
        instance = original(config)

        async def stalled(request):
            await asyncio.Future()

        instance.client_kwargs["transport"] = httpx2.MockTransport(stalled)
        return instance

    monkeypatch.setattr(script, "apple_client", client)
    monkeypatch.setattr(script, "PROVIDER_DEADLINE", 0.01)
    with pytest.raises(script.SetupError):
        run(endpoints)
    assert endpoints.count("/api/v1/auth/logout") == 1


def test_getpass_fallback_cannot_echo_secrets(monkeypatch):
    def fallback(*args, **kwargs):
        warnings.warn("echo fallback", getpass.GetPassWarning, stacklevel=1)
        pytest.fail("getpass fallback continued after warning")

    monkeypatch.setattr(script.getpass, "getpass", fallback)
    with pytest.raises(script.SetupError, match="hidden input"):
        script.read_hidden("Secret: ")


def test_cli_stdout_is_only_validated_subject(endpoints, monkeypatch, capsys):
    original = script.provision

    async def provision(config):
        def announce(message):
            endpoints.announce(message)
            print(message, file=sys.stderr)

        return await original(config, read_secret=endpoints.read_secret, announce=announce)

    monkeypatch.setattr(script, "provision", provision)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    assert script.main([]) == 0
    captured = capsys.readouterr()
    assert captured.out == SUBJECT + "\n"
    for secret in (PASSWORD, TOTP, CODE, CLIENT_SECRET, COOKIE, ACCESS, REFRESH):
        assert secret not in captured.err


def test_cli_never_echoes_command_line_values(capsys):
    assert script.main(["--callback-url", CODE]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert CODE not in captured.err


def test_cli_requires_local_terminal_before_reading_credentials(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert script.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "local terminal" in captured.err


def test_return_page_has_no_remote_assets_forms_or_scripts():
    page = (
        Path(__file__).resolve().parents[1] / "apps/web/public/apple-owner-setup.html"
    ).read_text()
    assert 'name="referrer" content="no-referrer"' in page
    assert 'content="no-store"' in page
    assert "<script" not in page
    assert "<form" not in page
    assert "src=" not in page
    assert "href=" not in page
    assert "does not enroll an account" in page
