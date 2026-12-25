"""Clearing a lockout: failed attempts go, and nothing else changes."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from hosted_helpers import PASSWORD, hosted_settings, login_values
from veytrix_api import auth, unlock_login
from veytrix_api.credentials import parse_totp_secret, totp_code
from veytrix_api.models import LoginAttemptRow, OwnerSessionRow
from veytrix_api.settings import BootRefused

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 23, 17, tzinfo=UTC)


@pytest.fixture(scope="module")
def database_url() -> str:
    return scratch_database("veytrix_unlock_test")


@pytest.fixture()
def db(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        session.execute(delete(LoginAttemptRow))
        session.execute(delete(OwnerSessionRow))
        session.commit()
        yield session
    engine.dispose()


def _code(moment: datetime) -> str:
    return totp_code(parse_totp_secret(login_values()[1]), int(moment.timestamp()) // 30)


def _sign_in(db: Session, moment: datetime, password: str = PASSWORD, client: str = "owner") -> str:
    return auth.sign_in(
        db, hosted_settings(), password=password, code=_code(moment), client=client, now=moment
    )


def _lock_everyone_out(db: Session, moment: datetime) -> None:
    for index in range(auth.MAX_FAILURES_TOTAL):
        with pytest.raises(auth.LoginRefused):
            _sign_in(db, moment, password="a stranger's guess", client=f"stranger-{index // 4}")


def test_owner_gets_back_in_and_everything_else_is_kept(db: Session) -> None:
    token = _sign_in(db, NOW)
    later = NOW + timedelta(minutes=1)
    _lock_everyone_out(db, later)
    with pytest.raises(auth.LoginThrottled):
        _sign_in(db, later)
    sessions = [(row.token_hash, row.expires_at) for row in db.scalars(select(OwnerSessionRow))]

    assert unlock_login.clear_failed_attempts(db) == auth.MAX_FAILURES_TOTAL

    kept = db.scalars(select(LoginAttemptRow)).all()
    assert [row.succeeded for row in kept] == [True]
    assert sessions == [
        (row.token_hash, row.expires_at) for row in db.scalars(select(OwnerSessionRow))
    ]
    assert auth.session_expiry(db, hosted_settings(), token, now=later) is not None
    assert _sign_in(db, later)
    assert unlock_login.clear_failed_attempts(db) == 0


def test_a_used_code_stays_used_and_the_limit_stays_on(db: Session) -> None:
    _sign_in(db, NOW)
    unlock_login.clear_failed_attempts(db)
    with pytest.raises(auth.LoginRefused):
        _sign_in(db, NOW)

    unlock_login.clear_failed_attempts(db)
    _lock_everyone_out(db, NOW)
    with pytest.raises(auth.LoginThrottled):
        _sign_in(db, NOW)


def test_command_prints_only_a_count(
    db: Session,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _lock_everyone_out(db, NOW)
    monkeypatch.setattr(unlock_login, "get_settings", hosted_settings)
    monkeypatch.setattr(unlock_login, "create_db_engine", lambda _s: create_engine(database_url))

    assert unlock_login.main() == 0
    output = capsys.readouterr()
    assert output.out == f"Failed sign-in attempts cleared: {auth.MAX_FAILURES_TOTAL}\n"
    assert output.err == ""


def test_command_failure_shows_no_address(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(unlock_login, "get_settings", hosted_settings)
    down = "postgresql+psycopg://veytrix:local-dev-only@127.0.0.1:1/veytrix"
    monkeypatch.setattr(unlock_login, "create_db_engine", lambda _s: create_engine(down))
    assert unlock_login.main() == 1

    def refuse() -> None:
        raise BootRefused("the reason")

    monkeypatch.setattr(unlock_login, "get_settings", refuse)
    assert unlock_login.main() == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        "Nothing was cleared: OperationalError.\nNothing was cleared: BootRefused.\n"
    )


def test_no_module_in_the_services_imports_it() -> None:
    for path in (ROOT / "services").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(item.name for item in node.names)]
            assert not any("unlock_login" in name for name in names), path.name
