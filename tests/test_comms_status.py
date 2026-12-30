"""Communication status uses persisted evidence without making provider requests."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from veytrix_api import claude_provider, language_status, worker
from veytrix_api.comms import work
from veytrix_api.db import get_db
from veytrix_api.main import create_app
from veytrix_api.models import AgentPresenceRow, ModelCallRow, PaperDeskRow
from veytrix_api.routers import comms
from veytrix_api.settings import Settings

NOW = datetime(2026, 12, 30, 18, tzinfo=UTC)


@pytest.fixture(scope="module")
def engine():
    instance = create_engine(scratch_database("veytrix_comms_status_test"))
    yield instance
    instance.dispose()


@pytest.fixture()
def db(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


@pytest.fixture()
def client(engine, db: Session, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(language_status, "_now", lambda: NOW)
    monkeypatch.setattr(worker, "_now", lambda: NOW)
    monkeypatch.setattr(work, "_now", lambda: NOW)

    def no_provider(*_args, **_kwargs):
        pytest.fail("A communication status read must not call a provider.")

    monkeypatch.setattr(claude_provider.urllib.request, "urlopen", no_provider)
    app = create_app(
        Settings(
            veytrix_env="local",
            veytrix_enable_live_broker=False,
            database_url=engine.url.render_as_string(hide_password=False),
            paper_desks_enabled=True,
            rate_limit_per_minute=10_000,
            comms_messages_per_minute=600,
        )
    )

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as instance:
        yield instance


def _provider_result(db: Session, *, age: int = 0, error: str | None = None) -> None:
    db.add(
        ModelCallRow(
            id=uuid.uuid4(),
            agent_code="SUPERVISOR-01",
            model="claude-haiku-4-5",
            provider_message_id=None if error else "msg_status_fixture",
            estimated_usd=Decimal(0),
            error_class=error,
            credential_fingerprint=language_status.credential_fingerprint(),
            created_at=NOW - timedelta(seconds=age),
        )
    )
    db.flush()


@pytest.mark.parametrize(
    ("case", "expected", "error"),
    [
        ("missing", "not_configured", "missing_key"),
        ("unverified", "disconnected", "not_verified"),
        ("verified", "connected", None),
        ("expired", "disconnected", "verification_expired"),
        ("rotated", "disconnected", "not_verified"),
        ("later_failure", "disconnected", "HTTPError:401"),
    ],
)
def test_flags_follow_current_key_verification_without_spend(
    case: str,
    expected: str,
    error: str | None,
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if case != "missing":
        monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-comms-status-never-real")
    if case in {"verified", "rotated"}:
        _provider_result(db)
    elif case == "expired":
        _provider_result(db, age=901)
    elif case == "later_failure":
        _provider_result(db, age=1)
        _provider_result(db, error="HTTPError:401")
    if case == "rotated":
        monkeypatch.setenv("ANTHROPIC_API_KEY", "another-fixture-comms-key")
    before = db.scalar(select(func.count()).select_from(ModelCallRow))
    response = client.get("/api/v1/comms/flags")
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == expected
    assert body["model_error_class"] == error
    if case == "verified":
        assert body["model_last_verified_at"] == NOW.isoformat()
    if case in {"missing", "unverified", "rotated"}:
        assert body["model_last_verified_at"] is None
    assert "No language model is configured" not in body["note"]
    assert body["flags"]["live_execution"] is False
    assert body["execution_permitted"] is False
    assert body["order_submitted"] is False
    assert "fixture-comms" not in response.text
    assert "msg_status_fixture" not in response.text
    assert db.scalar(select(func.count()).select_from(ModelCallRow)) == before


def test_flags_database_failure_is_not_reported_as_a_connection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(_db):
        raise SQLAlchemyError("fixture store unavailable")

    monkeypatch.setattr(comms, "language_state", unavailable)
    response = client.get("/api/v1/comms/flags")
    assert response.status_code == 503
    assert "fixture store unavailable" not in response.text


@pytest.mark.parametrize(
    ("age", "worker_id", "expected"),
    [
        (0, "worker", True),
        (31, "worker", True),
        (120, "worker", True),
        (121, "worker", False),
        (-1, "worker", False),
        (0, None, False),
    ],
)
def test_paper_presence_uses_the_same_bounded_freshness_as_operations(
    age: int, worker_id: str | None, expected: bool, client: TestClient, db: Session
) -> None:
    db.add(
        AgentPresenceRow(
            agent_code="CRYPTO-01",
            state="idle",
            lifecycle="blocked",
            heartbeat_at=NOW - timedelta(seconds=age),
            worker_id=worker_id,
            updated_at=NOW,
        )
    )
    db.flush()
    response = client.get("/api/v1/comms/presence")
    assert response.status_code == 200
    agent = next(item for item in response.json()["agents"] if item["agent_code"] == "CRYPTO-01")
    assert agent["heartbeat_fresh"] is expected
    assert agent["lifecycle"] == ("blocked" if expected else "offline")
    assert agent["worker_id"] == (worker_id if expected else None)


def test_legacy_presence_retains_its_thirty_second_window(client: TestClient, db: Session) -> None:
    client.app.state.settings = client.app.state.settings.model_copy(
        update={"paper_desks_enabled": False}
    )
    db.add(
        AgentPresenceRow(
            agent_code="CRYPTO-01",
            state="idle",
            lifecycle="idle",
            heartbeat_at=NOW - timedelta(seconds=31),
            worker_id="legacy-worker",
            updated_at=NOW,
        )
    )
    db.flush()
    body = client.get("/api/v1/comms/presence").json()
    agent = next(item for item in body["agents"] if item["agent_code"] == "CRYPTO-01")
    assert agent["heartbeat_fresh"] is False


def test_floor_refreshes_completed_work_without_repeating_heartbeat_only_updates(
    client: TestClient, db: Session
) -> None:
    job = PaperDeskRow(
        agent_code="CRYPTO-01",
        job_kind="crypto_market_analysis",
        state="idle",
        heartbeat_at=NOW - timedelta(seconds=30),
        last_success_at=NOW - timedelta(seconds=30),
        next_run_at=NOW + timedelta(seconds=30),
        interval_seconds=60,
        source_id="alpaca-crypto-us",
        data_at=NOW - timedelta(minutes=5),
        block_reason=None,
        latest_result_id=uuid.uuid4(),
        latest_summary="PRIVATE_RESULT_SENTINEL price 123456.789",
    )
    db.add(job)
    db.flush()
    first = client.post("/api/v1/comms/floor", json={})
    assert first.status_code == 200
    original = first.json()
    assert original["duplicate"] is False
    ids = {message["message_id"] for message in original["messages"]}
    job.heartbeat_at = NOW
    db.flush()
    unchanged = client.post("/api/v1/comms/floor", json={}).json()
    assert unchanged["duplicate"] is True
    assert {message["message_id"] for message in unchanged["messages"]} == ids

    job.last_success_at = NOW
    job.next_run_at = NOW + timedelta(seconds=60)
    job.data_at = NOW
    job.latest_result_id = uuid.uuid4()
    db.flush()
    refreshed = client.post("/api/v1/comms/floor", json={}).json()
    assert refreshed["duplicate"] is False
    assert not ids.intersection(message["message_id"] for message in refreshed["messages"])
    nyx = next(message for message in refreshed["messages"] if message["sender_id"] == "CRYPTO-01")
    assert nyx["meta"]["paper_job"]["last_success_at"] == NOW.isoformat()
    assert nyx["meta"]["paper_job"]["next_run_at"] == (NOW + timedelta(seconds=60)).isoformat()
    assert nyx["meta"]["paper_job"]["latest_result_id"] == str(job.latest_result_id)
    assert nyx["meta"]["paper_job"]["data_at"] == NOW.isoformat()
    assert "PRIVATE_RESULT_SENTINEL" not in json.dumps(refreshed)
    assert "123456.789" not in json.dumps(refreshed)

    job.state = "blocked"
    job.block_reason = "stale_data"
    db.flush()
    blocked = client.post("/api/v1/comms/floor", json={}).json()
    assert blocked["duplicate"] is False
    nyx = next(message for message in blocked["messages"] if message["sender_id"] == "CRYPTO-01")
    assert nyx["meta"]["paper_job"]["state"] == "blocked"
    assert "Recorded blocker: stale data" in nyx["content"]
