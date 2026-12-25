"""Hosted-mode settings with a throwaway login. None of these values is real."""

from __future__ import annotations

from functools import lru_cache

from veytrix_api.credentials import hash_password, new_totp_secret
from veytrix_api.settings import Settings

ORIGIN = "https://veytrix.example"
PASSWORD = "correct horse battery staple"
HOSTED_URL = "postgresql://veytrix:local-dev-only@postgres.railway.internal:5432/veytrix"
WEB_PROXY = "192.0.2.10"


@lru_cache
def login_values() -> tuple[str, str]:
    return hash_password(PASSWORD), new_totp_secret()


def hosted_settings(**overrides: object) -> Settings:
    password_hash, totp_secret = login_values()
    values: dict[str, object] = {
        "veytrix_env": "hosted",
        "veytrix_enable_live_broker": False,
        "database_url": HOSTED_URL,
        "rate_limit_per_minute": 10_000,
        "owner_password_hash": password_hash,
        "owner_totp_secret": totp_secret,
        "public_origin": ORIGIN,
        "trusted_proxy": WEB_PROXY,
    }
    return Settings(**{**values, **overrides})
