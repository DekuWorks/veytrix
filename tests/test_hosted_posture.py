"""Hosted mode starts only when it is private. The local rules in test_posture.py are unchanged."""

from __future__ import annotations

import pytest

from hosted_helpers import HOSTED_URL, ORIGIN, hosted_settings
from veytrix_api import worker
from veytrix_api.main import create_app
from veytrix_api.settings import (
    DEFAULT_DATABASE_URL,
    BootRefused,
    Settings,
    assert_boot_allowed,
    get_settings,
)


def test_complete_hosted_configuration_boots_without_cors() -> None:
    app = create_app(hosted_settings())

    assert app.state.settings.hosted
    assert app.state.settings.database_url.startswith("postgresql+psycopg://")
    names = [item.cls.__name__ for item in app.user_middleware]
    assert "OwnerAuthMiddleware" in names
    assert "CORSMiddleware" not in names


def test_local_app_has_no_login_middleware() -> None:
    app = create_app(Settings(veytrix_env="local", database_url=DEFAULT_DATABASE_URL))

    names = [item.cls.__name__ for item in app.user_middleware]
    assert "OwnerAuthMiddleware" not in names
    assert "CORSMiddleware" in names


@pytest.mark.parametrize(
    "missing",
    [
        {"owner_password_hash": ""},
        {"owner_totp_secret": ""},
        {"owner_password_hash": "", "owner_totp_secret": ""},
        {"owner_password_hash": "scrypt:2:8:1:AAAA:AAAA"},
        {"owner_totp_secret": "JBSWY3DPEHPK3PXP"},
    ],
)
def test_incomplete_login_refuses_to_boot(missing: dict[str, str]) -> None:
    with pytest.raises(BootRefused, match="auth gateway") as caught:
        create_app(hosted_settings(**missing))
    for value in missing.values():
        assert not value or value not in str(caught.value)


@pytest.mark.parametrize(
    "origin",
    ["", "http://veytrix.example", f"{ORIGIN}/", f"{ORIGIN}/app", "veytrix.example", "https://A.b"],
)
def test_public_origin_must_be_an_exact_https_origin(origin: str) -> None:
    with pytest.raises(BootRefused, match="VEYTRIX_PUBLIC_ORIGIN"):
        create_app(hosted_settings(public_origin=origin))


def test_hosted_api_needs_the_web_proxy_address() -> None:
    with pytest.raises(BootRefused, match="VEYTRIX_TRUSTED_PROXY"):
        create_app(hosted_settings(trusted_proxy=""))


@pytest.mark.parametrize(
    "url",
    [
        DEFAULT_DATABASE_URL,
        "postgresql://veytrix:local-dev-only@db.example.com:5432/veytrix",
        "postgresql://veytrix:local-dev-only@railway.internal.example.com:5432/veytrix",
        "postgresql://veytrix:local-dev-only@monorail.proxy.rlwy.net:5432/veytrix",
        f"{HOSTED_URL}?host=db.example.com",
        f"{HOSTED_URL}?hostaddr=203.0.113.7",
    ],
)
def test_hosted_database_must_be_on_the_private_network(url: str) -> None:
    with pytest.raises(BootRefused, match="DATABASE_URL"):
        create_app(hosted_settings(database_url=url))


def test_local_mode_refuses_a_railway_database_and_a_host_override() -> None:
    for url in (HOSTED_URL, f"{DEFAULT_DATABASE_URL}?host=db.example.com"):
        with pytest.raises(BootRefused, match="DATABASE_URL"):
            create_app(Settings(veytrix_env="local", database_url=url))


def test_hosted_mode_keeps_every_live_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(BootRefused, match="Live broker"):
        create_app(hosted_settings(veytrix_enable_live_broker=True))
    with pytest.raises(BootRefused, match="VEYTRIX_MODE"):
        create_app(hosted_settings(veytrix_mode="live"))
    for name in ("MAC01_LIVE_CONFIRM", "ALPACA_LIVE_API_KEY", "ALPACA_LIVE_SECRET_KEY"):
        with monkeypatch.context() as patch:
            patch.setenv(name, "placeholder")
            with pytest.raises(BootRefused, match=name) as caught:
                create_app(hosted_settings())
            assert "placeholder" not in str(caught.value)


def test_worker_needs_the_private_database_but_not_the_login() -> None:
    assert_boot_allowed(
        hosted_settings(owner_password_hash="", owner_totp_secret="", public_origin="")
    )


@pytest.mark.parametrize(
    ("env", "url", "refused"),
    [("local", DEFAULT_DATABASE_URL, True), ("hosted", HOSTED_URL, False)],
)
def test_worker_refuses_port_5432_only_in_local_mode(
    monkeypatch: pytest.MonkeyPatch, env: str, url: str, refused: bool
) -> None:
    monkeypatch.setenv("VEYTRIX_ENV", env)
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        if refused:
            with pytest.raises(BootRefused, match="5432"):
                worker.assert_veytrix_database()
        else:
            worker.assert_veytrix_database()
    finally:
        get_settings.cache_clear()
