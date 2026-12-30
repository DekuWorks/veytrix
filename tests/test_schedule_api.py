"""MAC-01 daemon observations use a disposable database, never a provider call."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from mac01_helpers import RUN_AT, config, sqlite_engine
from veytrix_api.db import get_db
from veytrix_api.main import create_app
from veytrix_api.models import Base, Mac01StateRow, PaperAccountRow, PaperBrokerStatusRow
from veytrix_api.paper_book import account_row
from veytrix_api.routers import strategies
from veytrix_api.settings import Settings
from veytrix_quant.mac01.config import UnsafeConfiguration, load_config
from veytrix_quant.mac01.ledger import Ledger
from veytrix_quant.mac01.schedule import RUN_DELAY_AFTER_OPEN

BASE = "/api/v1/strategies/mac-01"


@pytest.fixture()
def engine(monkeypatch):
    monkeypatch.setattr(strategies, "_now", lambda: RUN_AT)
    result = sqlite_engine().execution_options(schema_translate_map={"private": None})
    Base.metadata.create_all(
        result, tables=[PaperAccountRow.__table__, PaperBrokerStatusRow.__table__]
    )
    Ledger(result).state()
    with Session(result) as db:
        account_row(db, RUN_AT)
        db.commit()
    yield result
    result.dispose()


def _client(engine) -> TestClient:
    settings = Settings(
        veytrix_env="local",
        veytrix_enable_live_broker=False,
        database_url="postgresql+psycopg://veytrix:local-dev-only@127.0.0.1:1/veytrix",
    )
    app = create_app(settings)

    def database():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = database
    return TestClient(app)


def _observe(engine, *, checked_at=RUN_AT, config_changes=None, details_changes=None, **changes):
    effective = config(**(config_changes or {}))
    details = {
        "strategy_id": "MAC-01",
        "strategy_version": "mac-01.3",
        "symbol": "AAPL",
        "mode": "paper",
        "live_execution": False,
        "config": effective.model_dump(mode="json", exclude={"expected_account_number"}),
        "submission_enabled": True,
        "dry_run": False,
        "owner_paused": False,
        "strategy_paused": False,
        "next_run_at": (RUN_AT + timedelta(days=1)).isoformat(),
        **(details_changes or {}),
    }
    with Session(engine) as db, db.begin():
        db.add(
            PaperBrokerStatusRow(
                id="alpaca-paper",
                checked_at=checked_at,
                details=details,
                **{
                    "state": "connected",
                    "account_status": "ACTIVE",
                    "trading_blocked": False,
                    "error_class": None,
                    **changes,
                },
            )
        )


def test_schedule_status_does_not_start_and_does_not_read_a_calendar(engine) -> None:
    with _client(engine) as client:
        response = client.get("/api/v1/strategies/mac-01/schedule")
        again = client.get("/api/v1/strategies/mac-01/schedule")
        posted = client.post("/api/v1/strategies/mac-01/schedule")
        started = client.post("/api/v1/strategies/mac-01/schedule/start")
        paths = client.app.openapi()["paths"]

    body = response.json()
    assert response.status_code == 200
    assert again.json() == body
    assert posted.status_code == 405
    assert started.status_code == 404
    assert body["strategy"] == "mac-01"
    assert body["timezone"] == "America/New_York"
    assert body["run_clock"] == "09:35"
    assert body["delay_after_open_minutes"] == 5
    assert body["delay_after_open_minutes"] == int(RUN_DELAY_AFTER_OPEN.total_seconds() // 60)
    assert body["calendar"] == "not_read"
    assert body["next_session"] == "unknown"
    assert body["running"] is False
    assert body["process"] == "absent"
    assert body["submit_flag"] is False
    assert body["can_start"] is False
    assert body["config_valid"] is True
    assert body["config_mode"] == "paper"
    assert body["config_submit_orders"] is False
    assert body["config_live_enabled"] is False
    assert body["alpaca_called"] is False
    assert body["execution_permitted"] is False
    assert body["order_submitted"] is False
    assert body["order_route"] == "absent"
    assert body["source"] == "local_config"
    assert body["daemon"]["process"] == "absent"
    assert body["daemon"]["submission_enabled"] is False
    assert body["daemon"]["checked_at"] is None
    assert "does not start the scheduler" in body["note"]
    assert "order_id" not in body
    assert set(paths["/api/v1/strategies/mac-01/schedule"]) == {"get"}
    with Session(engine) as db:
        assert list(db.scalars(select(PaperBrokerStatusRow))) == []


def test_a_live_looking_config_still_cannot_start(engine, monkeypatch) -> None:
    shipped = load_config()
    live_looking = shipped.model_copy(
        update={
            "mode": "live",
            "live_enabled": True,
            "submit_orders": True,
            "expected_account_number": "PAPERACCT",
        }
    )
    monkeypatch.setattr(
        "veytrix_api.routers.strategies.load_config", lambda path=None: live_looking
    )

    with _client(engine) as client:
        response = client.get("/api/v1/strategies/mac-01/schedule")

    body = response.json()
    assert response.status_code == 200
    assert body["config_mode"] == "live"
    assert body["config_submit_orders"] is True
    assert body["config_live_enabled"] is True
    assert body["submit_flag"] is False
    assert body["can_start"] is False
    assert body["running"] is False
    assert body["alpaca_called"] is False
    assert body["execution_permitted"] is False
    assert body["order_submitted"] is False


def test_an_unsafe_config_still_cannot_start(engine, monkeypatch) -> None:
    def refuse(path=None):
        raise UnsafeConfiguration("refused")

    monkeypatch.setattr("veytrix_api.routers.strategies.load_config", refuse)

    with _client(engine) as client:
        response = client.get("/api/v1/strategies/mac-01/schedule")

    body = response.json()
    assert response.status_code == 200
    assert body["config_valid"] is False
    assert body["config_mode"] is None
    assert body["config_submit_orders"] is None
    assert body["can_start"] is False
    assert body["running"] is False
    assert body["alpaca_called"] is False


def test_fresh_daemon_uses_observed_config_and_schedule_without_api_execution(engine):
    _observe(engine)
    with _client(engine) as client:
        schedule = client.get(f"{BASE}/schedule").json()
        status = client.get(f"{BASE}/status").json()
    assert schedule["process"] == "running" and schedule["running"] is True
    assert schedule["source"] == "daemon_status"
    assert schedule["calendar"] == "daemon_observed"
    assert schedule["next_session"] == "2026-11-10"
    assert schedule["config_submit_orders"] is True and schedule["submit_flag"] is True
    assert schedule["daemon"] == status["daemon"]
    observed = schedule["daemon"]
    assert observed["fresh"] is True and observed["connected"] is True
    assert observed["submission_enabled"] is True and observed["block_reason"] is None
    assert observed["checked_at"] == "2026-11-09T14:35:00Z"
    assert observed["next_run_at"] == "2026-11-10T14:35:00Z"
    assert status["order_submitter"] == "paper_service"
    assert status["config_submit_orders"] is True and status["order_route"] == "none"
    for field in ("alpaca_called", "execution_permitted", "order_submitted", "can_start"):
        assert schedule[field] is False
    assert schedule["order_route"] == "absent"


@pytest.mark.parametrize("age", [121, -1])
def test_stale_or_future_evidence_cannot_claim_current_readiness(engine, age):
    _observe(engine, checked_at=RUN_AT - timedelta(seconds=age))
    with _client(engine) as client:
        body = client.get(f"{BASE}/schedule").json()
    observed = body["daemon"]
    assert body["running"] is False and body["submit_flag"] is False
    assert observed["process"] == "stale" and observed["fresh"] is False
    assert observed["connected"] is False and observed["submission_enabled"] is False
    assert observed["block_reason"] == "stale_status"
    assert observed["checked_at"] is not None and observed["next_run_at"] is not None


@pytest.mark.parametrize("age, fresh", [(120, True), (120.001, False)])
def test_freshness_boundary_is_bounded_to_two_minutes(engine, age, fresh):
    _observe(engine, checked_at=RUN_AT - timedelta(seconds=age))
    with _client(engine) as client:
        observed = client.get(f"{BASE}/status").json()["daemon"]
    assert observed["fresh"] is fresh and observed["submission_enabled"] is fresh


@pytest.mark.parametrize("control", ["owner", "strategy", "kill_switch"])
def test_current_controls_override_an_earlier_ready_observation(engine, control):
    _observe(engine)
    with Session(engine) as db, db.begin():
        if control == "owner":
            db.get(PaperAccountRow, "paper-v1").paused = True
        else:
            setattr(
                db.get(Mac01StateRow, 1),
                "kill_switch" if control == "kill_switch" else "paused",
                True,
            )
    with _client(engine) as client:
        observed = client.get(f"{BASE}/status").json()["daemon"]
    assert observed["process"] == "running" and observed["connected"] is True
    assert observed["submission_enabled"] is False
    assert observed["block_reason"] == ("owner_paused" if control == "owner" else "strategy_paused")


def test_pause_response_immediately_clears_readiness_without_waiting_for_a_heartbeat(engine):
    _observe(engine)
    with _client(engine) as client:
        body = client.post(f"{BASE}/pause").json()
    assert body["paused"] is True
    assert body["daemon"]["submission_enabled"] is False
    assert body["daemon"]["strategy_paused"] is True


@pytest.mark.parametrize(
    "config_changes, details_changes",
    [
        ({}, {"dry_run": True, "submission_enabled": False}),
        ({"submit_orders": False}, {}),
    ],
)
def test_dry_run_is_running_but_never_ready_to_submit(engine, config_changes, details_changes):
    _observe(engine, config_changes=config_changes, details_changes=details_changes)
    with _client(engine) as client:
        body = client.get(f"{BASE}/schedule").json()
    assert body["running"] is True and body["submit_flag"] is False
    assert body["daemon"]["dry_run"] is True
    assert body["daemon"]["submission_enabled"] is False
    assert body["daemon"]["block_reason"] == "dry_run"


def test_resumed_controls_wait_for_a_confirming_daemon_check(engine):
    _observe(engine, details_changes={"owner_paused": True, "submission_enabled": False})
    with _client(engine) as client:
        observed = client.get(f"{BASE}/status").json()["daemon"]
    assert observed["owner_paused"] is False
    assert observed["submission_enabled"] is False
    assert observed["block_reason"] == "awaiting_daemon_check"


@pytest.mark.parametrize(
    "details_changes, reason",
    [
        ({"config": None}, "unverified_config"),
        ({"mode": "live"}, "invalid_status"),
        ({"submission_enabled": "true"}, "awaiting_daemon_check"),
    ],
)
def test_incomplete_or_malformed_observations_fail_closed(engine, details_changes, reason):
    _observe(engine, details_changes=details_changes)
    with _client(engine) as client:
        observed = client.get(f"{BASE}/status").json()["daemon"]
    assert observed["submission_enabled"] is False
    assert observed["block_reason"] == reason


@pytest.mark.parametrize(
    "config_changes",
    [
        {"mode": "live", "live_enabled": True},
        {"data_feed": "sip"},
        {"daily_loss_cutoff_usd": "21.00"},
    ],
)
def test_recorded_config_cannot_expand_the_paper_service_scope(engine, config_changes):
    _observe(engine, config_changes=config_changes)
    with _client(engine) as client:
        observed = client.get(f"{BASE}/status").json()["daemon"]
    assert observed["process"] == "running"
    assert observed["submission_enabled"] is False
    assert observed["block_reason"] == "unverified_config"


@pytest.mark.parametrize(
    "changes, connected, reason",
    [
        (
            {"state": "not_configured", "account_status": None, "trading_blocked": None},
            False,
            "not_configured",
        ),
        ({"state": "disconnected", "error_class": "HTTP_401"}, False, "account_unavailable"),
        ({"trading_blocked": True}, False, "account_unavailable"),
        ({"error_class": "calendar_unavailable"}, True, "calendar_unavailable"),
        ({"state": "error", "error_class": "private-untrusted-error-text"}, False, "daemon_error"),
    ],
)
def test_provider_problem_keeps_fresh_process_separate_from_readiness(
    engine, changes, connected, reason
):
    _observe(engine, **changes)
    with _client(engine) as client:
        response = client.get(f"{BASE}/schedule")
    observed = response.json()["daemon"]
    assert observed["process"] == "running" and observed["fresh"] is True
    assert observed["connected"] is connected
    assert observed["submission_enabled"] is False and observed["block_reason"] == reason
    assert "private-untrusted-error-text" not in response.text


def test_missing_owner_control_does_not_claim_ready(engine):
    _observe(engine)
    with Session(engine) as db, db.begin():
        db.delete(db.get(PaperAccountRow, "paper-v1"))
    with _client(engine) as client:
        observed = client.get(f"{BASE}/schedule").json()["daemon"]
    assert observed["owner_paused"] is None and observed["submission_enabled"] is False
    assert observed["block_reason"] == "owner_control_unavailable"


def test_hosted_fallback_reads_hosted_config_without_inventing_a_process(engine):
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(hosted=True)))
    )
    with Session(engine) as db:
        body = strategies.schedule_status(request, db).model_dump()
        status = strategies._status(db, db.get(Mac01StateRow, 1), hosted=True)
    assert body["source"] == "hosted_paper_config"
    assert body["config_submit_orders"] is True and status.config_submit_orders is True
    assert body["running"] is False and body["daemon"]["process"] == "absent"
    assert body["daemon"]["submission_enabled"] is False


def test_unavailable_observation_tables_do_not_claim_a_stopped_service():
    missing = sqlite_engine().execution_options(schema_translate_map={"private": None})
    Ledger(missing).state()
    try:
        with _client(missing) as client:
            body = client.get(f"{BASE}/schedule").json()
            status = client.get(f"{BASE}/status").json()
        assert body["process"] == "unavailable" and body["running"] is False
        assert body["daemon"]["block_reason"] == "status_unavailable"
        assert status["last_mode"] is None and status["daemon"]["submission_enabled"] is False
    finally:
        missing.dispose()
