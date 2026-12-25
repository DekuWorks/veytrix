"""The pre-deploy update must work for Railway's database user, which is not `veytrix`."""

from __future__ import annotations

import os

import pytest

from comms_helpers import DEFAULT, ROOT, _reachable, _swap
from veytrix_api.settings import get_settings

ROLE = "veytrix_railway_probe"
DATABASE = "veytrix_railway_test"


def _newest_revision() -> str:
    versions = ROOT / "services" / "api" / "alembic" / "versions"
    newest = max(path.stem for path in versions.glob("[0-9]*.py"))
    return newest.split("_", 1)[1]


def test_updates_reach_head_twice_as_another_database_user() -> None:
    source = os.environ.get("DATABASE_URL", DEFAULT)
    ci = os.environ.get("CI") == "true"
    if not ci and ":5432/" in source:
        pytest.skip("Refusing port 5432 outside CI. Set DATABASE_URL to 127.0.0.1:5433.")
    admin_url = _swap(source, "postgres")
    if not _reachable(admin_url):
        if ci:
            pytest.fail("PostgreSQL was not reachable for the migration test.")
        pytest.skip("PostgreSQL is not running locally.")

    import psycopg
    from alembic import command
    from alembic.config import Config

    server = source.split("@", 1)[1].rsplit("/", 1)[0]
    url = f"postgresql+psycopg://{ROLE}:local-dev-only@{server}/{DATABASE}"
    config = Config(str(ROOT / "services/api/alembic.ini"))

    def connect(target: str, **options: object):
        plain = target.replace("postgresql+psycopg://", "postgresql://", 1)
        return psycopg.connect(plain, connect_timeout=2, **options)

    with connect(admin_url, autocommit=True) as admin:

        def clean() -> None:
            admin.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
            admin.execute(f"DROP ROLE IF EXISTS {ROLE}")

        clean()
        admin.execute(f"CREATE ROLE {ROLE} SUPERUSER LOGIN PASSWORD 'local-dev-only'")
        admin.execute(f"CREATE DATABASE {DATABASE} OWNER {ROLE}")
        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("DATABASE_URL", url)
                patch.setenv("VEYTRIX_ENV", "local")
                patch.setenv("VEYTRIX_ENABLE_LIVE_BROKER", "0")
                get_settings.cache_clear()
                command.upgrade(config, "head")
                command.upgrade(config, "head")
            with connect(url) as connection:
                versions = connection.execute("SELECT version_num FROM alembic_version").fetchall()
                allowed = connection.execute(
                    "SELECT DISTINCT unnest(roles)::text FROM pg_policies"
                ).fetchall()
        finally:
            get_settings.cache_clear()
            clean()

    assert versions == [(_newest_revision(),)]
    assert allowed == [(ROLE,)]
