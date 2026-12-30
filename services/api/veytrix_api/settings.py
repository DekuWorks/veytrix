"""Process settings. Invalid or unsafe posture refuses to boot.

Two environments exist. `local` is the loopback desk with no login. `hosted` is
the private Railway deployment: its database must be on Railway's private
network, and the API also refuses to start until the owner login is complete.
"""

from __future__ import annotations

import os
from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qs, urlparse

from pydantic import AliasChoices, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from veytrix_api.credentials import CredentialError, parse_password_hash, parse_totp_secret
from veytrix_api.ratelimit import LOOPBACK_SUSTAINED_PER_MINUTE

DEFAULT_DATABASE_URL = "postgresql+psycopg://veytrix:local-dev-only@127.0.0.1:5432/veytrix"
LOCAL_ORIGINS = (
    "http://127.0.0.1:5173",
    "http://localhost:5173",
)
ALLOWED_DATABASE_HOSTS = frozenset({"127.0.0.1", "localhost", "postgres"})
HOSTED_DATABASE_SUFFIX = ".railway.internal"
# These exist only to place a live order. A hosted process never needs one.
LIVE_VARIABLES = ("MAC01_LIVE_CONFIRM", "ALPACA_LIVE_API_KEY", "ALPACA_LIVE_SECRET_KEY")
RUNTIME_MODES = ("development", "paper", "live")

# Not an environment variable and not a switch. This build leaves it False.
# Setting it True also refuses boot, so it cannot turn live mode on.
LIVE_OWNER_AUTHORIZATION = False


class BootRefused(RuntimeError):
    """The process must exit rather than serve an unsafe configuration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    veytrix_env: str = Field(
        default="local",
        validation_alias=AliasChoices("VEYTRIX_ENV", "veytrix_env"),
    )
    veytrix_enable_live_broker: bool = Field(
        default=False,
        validation_alias=AliasChoices("VEYTRIX_ENABLE_LIVE_BROKER", "veytrix_enable_live_broker"),
    )
    paper_desks_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("VEYTRIX_PAPER_DESKS_ENABLED", "paper_desks_enabled"),
    )
    database_url: str = Field(
        default=DEFAULT_DATABASE_URL,
        validation_alias=AliasChoices("DATABASE_URL", "database_url"),
    )
    rate_limit_per_minute: int = Field(
        default=LOOPBACK_SUSTAINED_PER_MINUTE,
        ge=1,
        le=10_000,
        validation_alias=AliasChoices("VEYTRIX_RATE_LIMIT_PER_MINUTE", "rate_limit_per_minute"),
    )
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("VEYTRIX_LOG_LEVEL", "log_level"),
    )
    paid_inference_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("VEYTRIX_PAID_INFERENCE", "paid_inference_enabled"),
    )
    ai_monthly_ceiling_usd: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        validation_alias=AliasChoices("VEYTRIX_AI_MONTHLY_CEILING_USD", "ai_monthly_ceiling_usd"),
    )
    ollama_url: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_OLLAMA_URL", "ollama_url"),
    )
    # Agent communication feature flags. `live_execution` is deliberately not a setting.
    flag_agent_chat: bool = Field(
        default=True,
        validation_alias=AliasChoices("VEYTRIX_FLAG_AGENT_CHAT", "flag_agent_chat"),
    )
    flag_group_chat: bool = Field(
        default=True,
        validation_alias=AliasChoices("VEYTRIX_FLAG_GROUP_CHAT", "flag_group_chat"),
    )
    flag_autonomous_discussions: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "VEYTRIX_FLAG_AUTONOMOUS_DISCUSSIONS", "flag_autonomous_discussions"
        ),
    )
    flag_voice_chat: bool = Field(
        default=False,
        validation_alias=AliasChoices("VEYTRIX_FLAG_VOICE_CHAT", "flag_voice_chat"),
    )
    comms_messages_per_minute: int = Field(
        default=30,
        ge=1,
        le=600,
        validation_alias=AliasChoices(
            "VEYTRIX_COMMS_MESSAGES_PER_MINUTE", "comms_messages_per_minute"
        ),
    )
    # Server-side Realtime doorbell. Both unset means Realtime is not configured.
    realtime_url: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_REALTIME_URL", "realtime_url"),
    )
    realtime_server_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("VEYTRIX_REALTIME_SERVER_KEY", "realtime_server_key"),
    )
    veytrix_mode: Literal["development", "paper", "live"] = Field(
        default="development",
        validation_alias=AliasChoices("VEYTRIX_MODE", "veytrix_mode"),
    )
    # Hosted sign-in. `scripts/create_owner_login.py` makes the two secret values.
    owner_password_hash: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("VEYTRIX_OWNER_PASSWORD_HASH", "owner_password_hash"),
    )
    owner_totp_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("VEYTRIX_OWNER_TOTP_SECRET", "owner_totp_secret"),
    )
    public_origin: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_PUBLIC_ORIGIN", "public_origin"),
    )
    trusted_proxy: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_TRUSTED_PROXY", "trusted_proxy"),
    )
    # Optional Google OIDC. A complete owner allowlist is required before it is offered.
    # The existing password and authenticator remain available when these are unset.
    google_client_id: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_GOOGLE_CLIENT_ID", "google_client_id"),
    )
    google_client_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("VEYTRIX_GOOGLE_CLIENT_SECRET", "google_client_secret"),
    )
    google_owner_email: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_GOOGLE_OWNER_EMAIL", "google_owner_email"),
    )
    google_owner_subject: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_GOOGLE_OWNER_SUBJECT", "google_owner_subject"),
    )
    apple_client_id: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_APPLE_CLIENT_ID", "apple_client_id"),
    )
    apple_client_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("VEYTRIX_APPLE_CLIENT_SECRET", "apple_client_secret"),
    )
    apple_owner_subject: str = Field(
        default="",
        validation_alias=AliasChoices("VEYTRIX_APPLE_OWNER_SUBJECT", "apple_owner_subject"),
    )
    twilio_account_sid: str = Field(
        default="",
        validation_alias=AliasChoices("TWILIO_ACCOUNT_SID", "twilio_account_sid"),
    )
    twilio_auth_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("TWILIO_AUTH_TOKEN", "twilio_auth_token"),
    )
    twilio_verify_service_sid: str = Field(
        default="",
        validation_alias=AliasChoices("TWILIO_VERIFY_SERVICE_SID", "twilio_verify_service_sid"),
    )
    owner_phone_e164: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("VEYTRIX_OWNER_PHONE_E164", "owner_phone_e164"),
    )

    @field_validator("database_url")
    @classmethod
    def _name_the_driver(cls, value: str) -> str:
        """Railway gives a plain `postgresql://` URL. This build uses psycopg 3."""

        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @property
    def hosted(self) -> bool:
        return self.veytrix_env == "hosted"


def assert_boot_allowed(settings: Settings) -> None:
    """Fail closed before the process accepts traffic.

    Only `local` and `hosted` are accepted, and live broker mode cannot opt in
    to either. A local database host must be loopback or the Compose service
    name. A hosted one must be on Railway's private network. The API also calls
    `assert_login_configured`; the worker and migrations accept no requests, so
    they do not need the login secrets. This API process never places an order;
    the MAC-01 bot enforces its own live gate.
    """

    if LIVE_OWNER_AUTHORIZATION:
        raise BootRefused(
            "Refusing to boot: the live owner authorization constant must stay false. "
            "It is not a switch for live mode."
        )
    if settings.veytrix_mode == "live":
        raise BootRefused(
            "Refusing to boot: VEYTRIX_MODE is live. "
            "Live mode stays disabled until a separate owner authorization."
        )
    if settings.veytrix_enable_live_broker:
        raise BootRefused(
            "Refusing to boot: VEYTRIX_ENABLE_LIVE_BROKER is set. "
            "Live broker connections are not permitted."
        )
    if settings.veytrix_env not in ("local", "hosted"):
        raise BootRefused(
            "Refusing to boot: VEYTRIX_ENV is not local or hosted, "
            "so no auth gateway is configured."
        )
    parsed = urlparse(settings.database_url)
    host = parsed.hostname
    # libpq lets a query parameter replace the host in the URL, which would skip the check.
    if {"host", "hostaddr", "service"} & set(parse_qs(parsed.query, keep_blank_values=True)):
        raise BootRefused("Refusing to boot: DATABASE_URL overrides its host in the query string.")
    if settings.hosted:
        if host is None or not host.endswith(HOSTED_DATABASE_SUFFIX):
            raise BootRefused(
                "Refusing to boot: DATABASE_URL host is not on the Railway private network."
            )
        present = [name for name in LIVE_VARIABLES if os.environ.get(name)]
        if present:
            raise BootRefused(
                f"Refusing to boot: {', '.join(present)} must not be set in hosted mode."
            )
        return
    if host not in ALLOWED_DATABASE_HOSTS:
        raise BootRefused(
            "Refusing to boot: DATABASE_URL host is not local. "
            "Allowed hosts are 127.0.0.1, localhost, and postgres."
        )


def assert_login_configured(settings: Settings) -> None:
    """A hosted API without a complete login is public, so it must not start."""

    if not settings.hosted:
        return
    try:
        parse_password_hash(settings.owner_password_hash.get_secret_value())
        parse_totp_secret(settings.owner_totp_secret.get_secret_value())
    except CredentialError as exc:
        raise BootRefused(
            "Refusing to boot: hosted mode needs a complete auth gateway. "
            f"{exc} Check VEYTRIX_OWNER_PASSWORD_HASH and VEYTRIX_OWNER_TOTP_SECRET."
        ) from None
    origin = urlparse(settings.public_origin)
    if (
        origin.scheme != "https"
        or not origin.hostname
        or settings.public_origin != f"https://{origin.netloc}".lower()
        or "@" in origin.netloc
    ):
        raise BootRefused(
            "Refusing to boot: VEYTRIX_PUBLIC_ORIGIN must look like https://example.com, "
            "in lower case, with no path."
        )
    proxy = settings.trusted_proxy.strip()
    if not proxy or any(char.isspace() for char in proxy) or "/" in proxy:
        raise BootRefused(
            "Refusing to boot: VEYTRIX_TRUSTED_PROXY must be the web service host or address."
        )


@lru_cache
def get_settings() -> Settings:
    try:
        settings = Settings()
    except ValidationError as exc:
        raise BootRefused(
            "Refusing to boot: configuration is invalid. "
            "Live broker mode is not accepted, and VEYTRIX_ENV must be local or hosted."
        ) from exc
    assert_boot_allowed(settings)
    return settings
