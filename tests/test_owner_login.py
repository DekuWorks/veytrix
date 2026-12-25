"""Hosted sign-in against a real scratch Postgres."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from hosted_helpers import ORIGIN, PASSWORD, WEB_PROXY, hosted_settings, login_values
from veytrix_api import auth
from veytrix_api.credentials import parse_totp_secret, totp_code
from veytrix_api.main import create_app
from veytrix_api.models import LoginAttemptRow, OwnerSessionRow

LOGIN = auth.LOGIN_PATH
SESSION = "/api/v1/auth/session"
LOGOUT = "/api/v1/auth/logout"
DIAGNOSTICS = "/api/v1/diagnostics"
WRITE = {"Origin": ORIGIN}
METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")


@pytest.fixture(scope="module")
def database_url() -> str:
    return scratch_database("veytrix_login_test")


@pytest.fixture()
def app(database_url: str) -> Iterator:
    application = create_app(hosted_settings())
    # The hosted boot rule has passed. Point the engine at the scratch database for the test.
    application.state.engine.dispose()
    application.state.engine = create_engine(database_url)
    with Session(application.state.engine) as db:
        db.execute(delete(LoginAttemptRow))
        db.execute(delete(OwnerSessionRow))
        db.commit()
    yield application
    application.state.engine.dispose()


@pytest.fixture()
def client(app) -> Iterator[TestClient]:
    with TestClient(app, base_url=ORIGIN) as test_client:
        yield test_client


def code(offset: int = 0) -> str:
    return totp_code(parse_totp_secret(login_values()[1]), int(time.time()) // 30 + offset)


def sign_in(client: TestClient, password: str = PASSWORD, value: str | None = None, **headers):
    return client.post(
        LOGIN,
        json={"password": password, "code": value or code()},
        headers={**WRITE, **headers},
    )


def every_path(app) -> list[str]:
    paths = set(app.openapi()["paths"]) | {"/api/v1/openapi.json"}
    return sorted(paths)


def test_every_route_is_private_except_health_and_login(app) -> None:
    paths = every_path(app)
    assert len(paths) > 50
    opened = set()
    seen = 0
    with TestClient(app, base_url=ORIGIN, client=(WEB_PROXY, 50000)) as client:
        for path in paths:
            url = path.replace("{", "").replace("}", "")
            for method in METHODS:
                # nginx would set a caller address. A fresh one keeps the burst
                # from standing in for the login check.
                caller = {"X-Real-IP": f"203.0.{seen // 250}.{seen % 250}"}
                seen += 1
                response = client.request(method, url, headers={**WRITE, **caller})
                if response.status_code != 401:
                    opened.add((method, path))
    assert opened == {("GET", "/api/v1/health"), ("POST", LOGIN)}


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/docs",
        "/api/v1/not-a-route",
        "/api/v1/health/",
        "/api/v1/health/../diagnostics",
        "//api/v1/diagnostics",
        "/api/v1/auth/login/",
    ],
)
def test_unknown_and_odd_paths_are_private_too(client: TestClient, path: str) -> None:
    assert client.get(path, follow_redirects=False).status_code == 401


def test_health_says_nothing_but_ok(client: TestClient) -> None:
    assert client.get("/api/v1/health").json() == {"status": "ok"}


def test_sign_in_sets_a_locked_down_cookie_and_opens_the_api(app, client: TestClient) -> None:
    response = sign_in(client)

    assert response.status_code == 200, response.text
    assert response.json()["signed_in"] is True
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-veytrix_session=")
    for part in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert part in cookie
    assert "Domain" not in cookie

    token = client.cookies[auth.COOKIE_NAME]
    assert token not in response.text
    with Session(app.state.engine) as db:
        assert token not in {row.token_hash for row in db.scalars(select(OwnerSessionRow))}

    body = client.get(DIAGNOSTICS)
    assert body.status_code == 200
    assert body.headers["cache-control"] == "no-store"
    assert body.json()["env"] == "hosted"
    assert body.json()["auth"] == "owner_session"
    assert body.json()["csrf"] == "origin_check"
    assert body.json()["trading_mode"] == "paper"
    assert body.json()["live_broker"] == "disabled"
    assert client.get(SESSION).json()["signed_in"] is True


def test_wrong_password_and_wrong_code_look_the_same(client: TestClient) -> None:
    wrong = "000000" if code() != "000000" else "000001"
    first = sign_in(client, password="not the password at all")
    second = sign_in(client, value=wrong)

    assert first.status_code == second.status_code == 401
    assert first.json() == second.json()
    assert "set-cookie" not in first.headers and "set-cookie" not in second.headers
    assert client.get(DIAGNOSTICS).status_code == 401


def test_rejected_input_is_not_echoed(client: TestClient) -> None:
    response = client.post(
        LOGIN, json={"password": "my-secret-phrase", "code": "12"}, headers=WRITE
    )

    assert response.status_code == 422
    assert "my-secret-phrase" not in response.text


def test_a_code_works_once(client: TestClient) -> None:
    value = code()
    assert sign_in(client, value=value).status_code == 200
    client.cookies.clear()
    assert sign_in(client, value=value).status_code == 401


def test_failures_are_limited_per_caller_even_with_the_right_password(app) -> None:
    with TestClient(app, base_url=ORIGIN, client=("203.0.113.9", 50000)) as attacker:
        for _ in range(auth.MAX_FAILURES_PER_CLIENT):
            assert sign_in(attacker, password="wrong password here").status_code == 401
        blocked = sign_in(attacker)
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == "900"
        # A forged header must not open a fresh lockout bucket for the same peer.
        forged = sign_in(attacker, **{"X-Real-IP": "198.51.100.4"})
        assert forged.status_code == 429

    with TestClient(app, base_url=ORIGIN, client=("198.51.100.4", 50000)) as other:
        assert sign_in(other).status_code == 200


def test_failures_are_limited_in_total(app, client: TestClient) -> None:
    with Session(app.state.engine) as db:
        for index in range(auth.MAX_FAILURES_TOTAL):
            db.add(
                LoginAttemptRow(
                    client_hash=f"{index:064d}", succeeded=False, created_at=datetime.now(UTC)
                )
            )
        db.commit()
    assert sign_in(client).status_code == 429


def test_old_failures_expire(app, client: TestClient) -> None:
    old = datetime.now(UTC) - auth.ATTEMPT_WINDOW - timedelta(seconds=1)
    with Session(app.state.engine) as db:
        for index in range(auth.MAX_FAILURES_TOTAL):
            db.add(LoginAttemptRow(client_hash=f"{index:064d}", succeeded=False, created_at=old))
        db.commit()
    assert sign_in(client).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": f"{ORIGIN}.evil.example"},
        {"Origin": "http://veytrix.example"},
    ],
)
def test_writes_need_the_site_origin_even_when_signed_in(
    client: TestClient, headers: dict[str, str]
) -> None:
    note = {"title": "Origin test", "body": "Stored only from the site."}
    assert client.post(LOGIN, json={"password": PASSWORD, "code": code()}, headers=headers)
    assert sign_in(client).status_code == 200

    refused = client.post("/api/v1/research/notes", json=note, headers=headers)
    allowed = client.post("/api/v1/research/notes", json=note, headers=WRITE)

    assert refused.status_code == 403
    assert allowed.status_code == 200


def test_sign_out_ends_the_session_on_the_server(client: TestClient) -> None:
    sign_in(client)
    token = client.cookies[auth.COOKIE_NAME]
    assert client.post(LOGOUT, headers=WRITE).status_code == 200

    replay = client.get(DIAGNOSTICS, headers={"Cookie": f"{auth.COOKIE_NAME}={token}"})
    assert replay.status_code == 401


@pytest.mark.parametrize(
    "change",
    [
        {"expires_at": datetime.now(UTC) - timedelta(seconds=1)},
        {"last_seen_at": datetime.now(UTC) - auth.IDLE_LIFETIME - timedelta(minutes=1)},
        {"credential_fingerprint": "0" * 64},
    ],
)
def test_expired_idle_and_rotated_sessions_are_refused(
    app, client: TestClient, change: dict[str, object]
) -> None:
    sign_in(client)
    with Session(app.state.engine) as db:
        row = db.scalars(select(OwnerSessionRow)).one()
        for name, value in change.items():
            setattr(row, name, value)
        db.commit()
    assert client.get(DIAGNOSTICS).status_code == 401


def test_made_up_cookies_are_refused(client: TestClient) -> None:
    for value in ("x", "a" * 43, "a" * 5000, "", '"', "../../etc"):
        response = client.get(DIAGNOSTICS, headers={"Cookie": f"{auth.COOKIE_NAME}={value}"})
        assert response.status_code == 401


def test_database_outage_refuses_instead_of_opening(app, client: TestClient) -> None:
    sign_in(client)
    app.state.engine.dispose()
    app.state.engine = create_engine(
        "postgresql+psycopg://veytrix:local-dev-only@127.0.0.1:1/veytrix"
    )
    response = client.get(DIAGNOSTICS)

    assert response.status_code == 503
    assert "local-dev-only" not in response.text


def test_rate_limit_is_per_caller_and_ignores_a_forged_real_ip(database_url: str) -> None:
    application = create_app(hosted_settings(rate_limit_per_minute=2))
    application.state.engine.dispose()
    application.state.engine = create_engine(database_url)
    with TestClient(application, base_url=ORIGIN, client=("203.0.113.9", 50000)) as first:
        assert [first.get(DIAGNOSTICS).status_code for _ in range(3)] == [401, 401, 429]
        forged = first.get(DIAGNOSTICS, headers={"X-Real-IP": "198.51.100.4"})
        assert forged.status_code == 429
    with TestClient(application, base_url=ORIGIN, client=("198.51.100.4", 50000)) as other:
        assert other.get(DIAGNOSTICS).status_code == 401
    application.state.engine.dispose()


def test_local_mode_ignores_the_forwarded_address_and_has_no_login() -> None:
    from veytrix_api.settings import DEFAULT_DATABASE_URL, Settings

    application = create_app(
        Settings(veytrix_env="local", database_url=DEFAULT_DATABASE_URL, rate_limit_per_minute=2)
    )
    with TestClient(application) as client:
        assert client.get(SESSION, headers={"X-Real-IP": "203.0.113.1"}).json() == {
            "auth": "not_configured",
            "signed_in": False,
            "expires_at": None,
        }
        refused = client.post(LOGIN, json={"password": "anything", "code": "123456"})
        assert refused.status_code == 409
        third = client.get(SESSION, headers={"X-Real-IP": "203.0.113.2"})
        assert third.status_code == 429
    application.state.engine.dispose()


def test_websocket_handshake_is_refused() -> None:
    import anyio

    sent: list[dict] = []

    async def unreachable(_scope, _receive, _send) -> None:
        raise AssertionError("The application saw a WebSocket.")

    async def send(message: dict) -> None:
        sent.append(message)

    middleware = auth.OwnerAuthMiddleware(unreachable, hosted_settings())
    anyio.run(middleware, {"type": "websocket", "path": "/api/v1/health"}, None, send)
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_login_logs_hold_no_secret(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    logger = logging.getLogger("veytrix")
    # The scratch migration's logging config disables loggers that already exist.
    logger.disabled = False
    logger.addHandler(caplog.handler)
    try:
        value = code()
        sign_in(client, value=value)
    finally:
        logger.removeHandler(caplog.handler)
    token = client.cookies[auth.COOKIE_NAME]
    logged = json.dumps([record.__dict__ for record in caplog.records], default=str)
    assert "/api/v1/auth/login" in logged
    assert PASSWORD not in logged and token not in logged


def test_only_a_get_of_health_skips_the_rate_limit() -> None:
    from veytrix_api.settings import DEFAULT_DATABASE_URL, Settings

    local = Settings(
        veytrix_env="local", database_url=DEFAULT_DATABASE_URL, rate_limit_per_minute=2
    )
    for settings in (hosted_settings(rate_limit_per_minute=2), local):
        for method in ("HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            application = create_app(settings)
            with TestClient(application, base_url=ORIGIN) as client:
                health = "/api/v1/health"
                statuses = [
                    client.request(method, health, headers=WRITE).status_code for _ in range(3)
                ]
                assert 429 not in statuses[:2] and statuses[2] == 429, (method, statuses)
                assert [client.get(health).status_code for _ in range(5)] == [200] * 5
            application.state.engine.dispose()
