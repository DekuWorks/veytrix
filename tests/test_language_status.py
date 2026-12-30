"""Shared provider verification and cost reservations use real scratch Postgres."""

from __future__ import annotations

import json
import time
import urllib.error
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from hosted_helpers import ORIGIN, PASSWORD, hosted_settings, login_values
from veytrix_api import auth
from veytrix_api import claude_provider as provider
from veytrix_api import language_status as status
from veytrix_api.credentials import parse_totp_secret, totp_code
from veytrix_api.main import create_app
from veytrix_api.models import ModelCallRow, PaperBrokerStatusRow, ResearchNoteRow

NOW = datetime(2026, 12, 30, 17, tzinfo=UTC)


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    # Rebuild only this named scratch schema; append-only audit rows stay immutable.
    url = scratch_database("veytrix_language_status_test")
    instance = create_engine(url)
    provider.reset()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-anthropic-key-never-real")
    monkeypatch.setattr(status, "_now", lambda: NOW)
    yield instance
    instance.dispose()
    provider.reset()


@pytest.fixture()
def db(engine):
    with Session(engine) as session:
        yield session


class Completion:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        for event in (
            {
                "type": "message_start",
                "message": {"id": "msg_verified_fixture", "model": "claude-haiku-4-5"},
            },
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Ready."}},
        ):
            yield b"data: " + json.dumps(event).encode() + b"\n"


@pytest.fixture()
def network(monkeypatch: pytest.MonkeyPatch):
    calls = []

    def request(req, *, timeout):
        assert req.full_url == provider.ANTHROPIC_URL
        assert timeout == provider.TIMEOUT_SECONDS
        calls.append(json.loads(req.data))
        return Completion()

    monkeypatch.setattr(provider.urllib.request, "urlopen", request)
    return calls


def _seed(
    db: Session, *, error: str | None = None, ago: timedelta = timedelta(0), fingerprint=None
):
    row = ModelCallRow(
        id=uuid.uuid4(),
        agent_code="SUPERVISOR-01",
        model="claude-haiku-4-5",
        provider_message_id=None if error else "msg_seeded_fixture",
        estimated_usd=Decimal(0),
        error_class=error,
        credential_fingerprint=fingerprint or status.credential_fingerprint(),
        created_at=NOW - ago,
    )
    db.add(row)
    db.commit()
    return row


def test_get_is_read_only_and_does_not_consider_key_presence_a_connection(db: Session, network):
    state = status.language_state(db)
    assert state["credential_present"] is True
    assert state["connected"] is False
    assert state["error_class"] == "not_verified"
    assert network == []
    assert db.scalar(select(func.count()).select_from(ModelCallRow)) == 0


def test_probe_is_real_bounded_persisted_and_reused_for_cooldown(db: Session, network):
    result = status.run_probe(db)
    assert result["probe_performed"] is True
    assert result["connected"] is True
    assert result["last_verified_at"] == NOW.isoformat()
    assert result["budget_remaining_calls"] == 4
    assert len(network) == 1
    assert network[0]["messages"][0]["content"] == "Reply with the single word ready."
    assert network[0]["max_tokens"] == 160
    assert "market data or task" in network[0]["system"]
    again = status.run_probe(db)
    assert again["probe_performed"] is False
    assert again["probe_skipped_reason"] == "recent_provider_result"
    assert len(network) == 1
    # A worker/API process restart does not discard the durable evidence.
    provider.reset()
    assert status.language_state(db)["connected"] is True
    rows = list(db.scalars(select(ModelCallRow)))
    assert len(rows) == 2
    assert sum(row.estimated_usd for row in rows) == Decimal("0.01")
    assert {row.error_class for row in rows} == {None, status.RESERVED}
    assert all(row.credential_fingerprint == status.credential_fingerprint() for row in rows)
    payload = json.dumps(result)
    assert "fixture-anthropic" not in payload
    assert status.credential_fingerprint() not in payload
    assert "msg_verified_fixture" not in payload


def test_latest_same_key_failure_overrides_prior_success(db: Session):
    _seed(db, ago=timedelta(minutes=2))
    _seed(db, error="HTTPError:401")
    state = status.language_state(db)
    assert state["connected"] is False
    assert state["error_class"] == "HTTPError:401"
    assert state["last_verified_at"] == (NOW - timedelta(minutes=2)).isoformat()


def test_verification_expires_after_fifteen_minutes_and_does_not_cross_keys(
    db: Session, monkeypatch: pytest.MonkeyPatch
):
    _seed(db, ago=timedelta(minutes=16))
    state = status.language_state(db)
    assert state["connected"] is False and state["error_class"] == "verification_expired"
    _seed(db)
    assert status.language_state(db)["connected"] is True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "different-fixture-key")
    changed = status.language_state(db)
    assert changed["connected"] is False and changed["error_class"] == "not_verified"
    assert changed["last_verified_at"] is None
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert status.language_state(db)["error_class"] == "missing_key"


def test_failed_requests_spend_shared_budget_across_process_resets_and_key_rotation(
    db: Session, monkeypatch: pytest.MonkeyPatch
):
    calls = []

    def denied(req, *, timeout):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 401, "private upstream body", {}, None)

    monkeypatch.setattr(provider.urllib.request, "urlopen", denied)
    for _ in range(5):
        provider.reset()  # A separate process/restart must not grant another budget.
        reply = provider.converse("SUPERVISOR-01", "Status", facts="No task.", db=db)
        assert reply.error_class == "HTTPError:401"
        assert reply.networked and reply.budget_reserved and reply.status_recorded
    provider.reset()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "rotated-fixture-key")
    denied_reply = provider.speak("SUPERVISOR-01", db=db)
    assert denied_reply.error_class == "budget_exhausted"
    assert denied_reply.networked is False
    assert len(calls) == 5
    assert db.scalar(select(func.sum(ModelCallRow.estimated_usd))) == Decimal("0.05")


def test_budget_survives_callers_rollback(db: Session, network):
    db.add(ResearchNoteRow(id=uuid.uuid4(), title="rollback fixture", body="Not committed."))
    db.flush()
    reply = provider.speak("SUPERVISOR-01", db=db)
    assert reply.origin == "model_generated" and reply.networked
    db.rollback()
    assert status.language_state(db)["connected"] is True
    assert db.scalar(select(func.sum(ModelCallRow.estimated_usd))) == Decimal("0.01")
    assert len(network) == 1


def test_stream_interruption_retains_budget_and_records_failure(db: Session, network):
    stream = provider.stream_converse("SUPERVISOR-01", "Status", facts="No task.", db=db)
    assert next(stream)[0] == "chunk"
    stream.close()
    assert len(network) == 1
    assert db.scalar(select(func.sum(ModelCallRow.estimated_usd))) == Decimal("0.01")
    assert status.latest_attempt(db).error_class == "request_interrupted"


def test_shared_reservations_cannot_race_past_five_cents(engine):
    def reserve(_index):
        with Session(engine) as db:
            try:
                status.reserve_attempt(db, "SUPERVISOR-01", "claude-haiku-4-5")
                return True
            except status.BudgetUnavailable as error:
                assert error.reason == "budget_exhausted"
                return False

    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(reserve, range(20)))
    assert sum(results) == 5


def test_probe_outage_has_cooldown_and_no_error_body(db: Session, monkeypatch: pytest.MonkeyPatch):
    def denied(req, *, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "private fixture body", {}, None)

    monkeypatch.setattr(provider.urllib.request, "urlopen", denied)
    first = status.run_probe(db)
    second = status.run_probe(db)
    assert first["probe_performed"] is True and first["error_class"] == "HTTPError:401"
    assert second["probe_performed"] is False
    assert second["probe_skipped_reason"] == "recent_provider_result"
    assert "private fixture" not in json.dumps(first)
    assert db.scalar(select(func.sum(ModelCallRow.estimated_usd))) == Decimal("0.01")


@pytest.mark.parametrize(
    ("age", "account_status", "blocked", "expected"),
    [
        (30, "ACTIVE", False, True),
        (121, "ACTIVE", False, False),
        (30, "ACCOUNT_UPDATED", False, False),
        (30, "ACTIVE", True, False),
    ],
)
def test_alpaca_requires_recent_active_unblocked_account_evidence(
    db: Session, age: int, account_status: str, blocked: bool, expected: bool
):
    db.add(
        PaperBrokerStatusRow(
            id="alpaca-paper",
            state="connected",
            checked_at=NOW - timedelta(seconds=age),
            account_status=account_status,
            trading_blocked=blocked,
            error_class=None,
            details={"private_fixture": "not returned"},
        )
    )
    db.commit()
    body = status.language_state(db)
    assert (body["alpaca_paper"] == "connected") is expected
    assert "private_fixture" not in json.dumps(body)


def test_probe_route_keeps_owner_auth_and_origin_checks(engine, network):
    app = create_app(hosted_settings())
    app.state.engine.dispose()
    app.state.engine = engine
    with TestClient(app, base_url=ORIGIN) as client:
        assert (
            client.post(
                "/api/v1/inference/language/probe", json={}, headers={"Origin": ORIGIN}
            ).status_code
            == 401
        )
        code = totp_code(parse_totp_secret(login_values()[1]), int(time.time()) // 30)
        login = client.post(
            auth.LOGIN_PATH, json={"password": PASSWORD, "code": code}, headers={"Origin": ORIGIN}
        )
        assert login.status_code == 200
        assert client.post("/api/v1/inference/language/probe", json={}).status_code == 403
        assert network == []
        response = client.post(
            "/api/v1/inference/language/probe", json={}, headers={"Origin": ORIGIN}
        )
        assert response.status_code == 200
        assert response.json()["connected"] is True
        assert response.json()["execution_permitted"] is False
        assert response.json()["order_submitted"] is False
        assert len(network) == 1
        assert client.get("/api/v1/inference/language").json()["connected"] is True
        assert len(network) == 1


def test_missing_ledger_prevents_real_network_request(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-no-db")
    reply = provider.converse("SUPERVISOR-01", "Status", facts="No task.")
    assert reply.error_class == "budget_store_unavailable"
    assert reply.networked is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("HTTP_401", "HTTP_401"),
        ("HTTPError:401", "HTTPError:401"),
        ("HTTP_401 secret-value", "provider_error"),
        ("https://provider.example/error?key=secret", "provider_error"),
    ],
)
def test_safe_provider_errors_preserve_status_codes_only(value, expected):
    from veytrix_api.language_status import _safe_error

    assert _safe_error(value) == expected
