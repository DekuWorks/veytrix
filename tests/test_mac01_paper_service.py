"""Paper daemon tests use fake broker/data/calendar and a disposable SQLite ledger."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from mac01_helpers import (
    ACCOUNT_NUMBER,
    RUN_AT,
    FakeBroker,
    account,
    calendar,
    config,
    market_data,
    orders,
    sqlite_engine,
    trading_env,
)
from veytrix_api.models import Base, PaperAccountRow, PaperBrokerStatusRow
from veytrix_api.paper_book import account_row
from veytrix_quant.mac01 import paper_service
from veytrix_quant.mac01.alpaca_trading import BrokerRejected, OrderRequest
from veytrix_quant.mac01.config import UnsafeConfiguration, load_config
from veytrix_quant.mac01.ledger import Ledger
from veytrix_quant.mac01.paper_service import (
    DEFAULT_CONFIG,
    PaperOnlyBroker,
    PaperService,
    assert_paper_config,
    serve,
)


def paper_env(**changes):
    return trading_env(live_api_key=None, live_secret_key=None, live_confirm=None, **changes)


@pytest.fixture()
def engine():
    result = sqlite_engine().execution_options(schema_translate_map={"private": None})
    Base.metadata.create_all(
        result, tables=[PaperAccountRow.__table__, PaperBrokerStatusRow.__table__]
    )
    with Session(result) as db:
        account_row(db, RUN_AT)
        db.commit()
    yield result
    result.dispose()


def set_owner_paused(engine, paused):
    with Session(engine) as db:
        db.get(PaperAccountRow, "paper-v1").paused = paused
        db.commit()


def service(engine, *, broker=None, cfg=None, env=None, clock=None, **options):
    fake = broker or FakeBroker()
    calls = []

    def clients(configured, _key, _secret):
        calls.append(configured.mode)
        return fake, market_data(), calendar()

    instance = PaperService(
        engine,
        cfg or config(),
        env or paper_env(),
        clock=clock or (lambda: RUN_AT),
        clients_factory=clients,
        **options,
    )
    return instance, fake, calls


def test_shipped_config_is_strict_paper_with_original_limits():
    cfg = load_config(DEFAULT_CONFIG)
    assert_paper_config(cfg, paper_env())
    assert cfg.mode == "paper" and not cfg.live_enabled and cfg.submit_orders
    assert cfg.symbol == "AAPL" and (cfg.fast_period, cfg.slow_period) == (20, 50)
    assert cfg.max_notional_per_trade == cfg.max_position_notional == 100
    assert cfg.max_orders_per_day == 2 and cfg.daily_loss_cutoff_usd == 20


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "live"},
        {"live_enabled": True},
        {"fast_period": 10},
        {"daily_loss_cutoff_usd": "21.00"},
        {"data_feed": "sip"},
    ],
)
def test_unsafe_config_is_refused_before_client_construction(engine, changes):
    called = []
    with pytest.raises(UnsafeConfiguration):
        PaperService(
            engine, config(**changes), paper_env(), clients_factory=lambda *a: called.append(a)
        )
    assert called == []


def test_live_environment_is_refused_before_client_construction(engine):
    called = []
    with pytest.raises(UnsafeConfiguration):
        PaperService(engine, config(), trading_env(), clients_factory=lambda *a: called.append(a))
    assert called == []


def test_actual_paper_submit_uses_existing_engine_and_keeps_other_positions_untouched(engine):
    broker = FakeBroker()
    unrelated = {"NVDA": {"quantity": "7", "source": "pre-existing"}}
    broker.other_positions = unrelated.copy()
    runner, broker, calls = service(engine, broker=broker)
    result = runner.tick()

    assert result["state"] == "connected" and result["account_status"] == "ACTIVE"
    assert result["details"]["submission_enabled"] is True
    assert result["details"]["last_run"]["decision"] == "SUBMITTED"
    assert calls == ["paper"]
    assert len(broker.submitted) == 1
    assert broker.submitted[0].symbol == "AAPL" and broker.submitted[0].notional == 100
    assert broker.other_positions == unrelated
    assert orders(engine)[0].mode == "paper"
    with Session(engine) as db:
        stored = db.get(PaperBrokerStatusRow, "alpaca-paper")
        public = json.dumps(stored.details)
        assert stored.state == "connected" and stored.account_status == "ACTIVE"
        assert stored.details["config"]["submit_orders"] is True
        assert stored.details["config"]["max_notional_per_trade"] == "100.00"
        assert "expected_account_number" not in stored.details["config"]
        assert ACCOUNT_NUMBER not in public
        assert all(secret not in public for secret in paper_env().secrets())
        assert broker.submitted[0].client_order_id not in public


@pytest.mark.parametrize(("dry_run", "submit_orders"), [(True, True), (False, False)])
def test_dry_run_never_submits_even_with_valid_paper_credentials(engine, dry_run, submit_orders):
    runner, broker, _calls = service(
        engine, dry_run=dry_run, cfg=config(submit_orders=submit_orders)
    )
    result = runner.tick()
    assert broker.submitted == [] and orders(engine) == []
    assert result["details"]["last_run"]["decision"] == "DRY_RUN"
    assert result["details"]["submission_enabled"] is False
    assert result["details"]["dry_run"] is True
    assert result["details"]["config"]["submit_orders"] is submit_orders


def test_missing_credentials_stays_alive_with_a_persisted_unconfigured_status(engine):
    clock = {"now": RUN_AT}
    runner, broker, calls = service(
        engine, env=paper_env(paper_api_key=None, paper_secret_key=None), clock=lambda: clock["now"]
    )
    first = runner.tick()
    assert (
        first["state"] == "not_configured" and first["error_class"] == "missing_paper_credentials"
    )
    clock["now"] += timedelta(seconds=60)
    assert runner.tick()["checked_at"] == clock["now"].isoformat()
    assert calls == [] and broker.account_calls == 0


def test_live_looking_key_in_paper_slot_never_constructs_a_client(engine):
    runner, broker, calls = service(engine, env=paper_env(paper_api_key="AK-test-incorrect"))
    result = runner.tick()
    assert result["state"] == "error" and result["error_class"] == "paper_credentials_refused"
    assert calls == [] and broker.account_calls == 0


def test_authentication_failure_is_disconnected_and_contains_no_response_or_account_identity(
    engine,
):
    clock = {"now": RUN_AT}
    env = paper_env()
    private_message = ACCOUNT_NUMBER + " " + " ".join(env.secrets())
    broker = FakeBroker(account_error=BrokerRejected(401, private_message))
    runner, broker, _calls = service(engine, env=env, broker=broker, clock=lambda: clock["now"])
    result = runner.tick()
    assert result["state"] == "disconnected" and result["error_class"] == "HTTP_401"
    public = json.dumps(result)
    assert ACCOUNT_NUMBER not in public and all(secret not in public for secret in env.secrets())
    assert result["account_status"] is None and broker.submitted == []
    clock["now"] += timedelta(seconds=30)
    runner.tick()
    assert broker.account_calls == 1
    clock["now"] += timedelta(seconds=30)
    runner.tick()
    assert broker.account_calls == 2


def test_health_polls_every_minute_but_strategy_does_not_repeat_and_restart_is_idempotent(engine):
    clock = {"now": RUN_AT}
    runner, broker, _calls = service(engine, clock=lambda: clock["now"])
    first = runner.tick()
    initial_calls = broker.account_calls
    assert first["details"]["next_run_at"] == "2026-11-10T14:35:00+00:00"
    clock["now"] += timedelta(seconds=30)
    runner.tick()
    assert broker.account_calls == initial_calls
    clock["now"] += timedelta(seconds=30)
    runner.tick()
    assert broker.account_calls == initial_calls + 1
    assert len(broker.submitted) == len(orders(engine)) == 1
    restarted, _same, _calls = service(engine, broker=broker, clock=lambda: clock["now"])
    assert restarted.tick()["details"]["last_run"]["decision"] == "NO_ACTION"
    assert len(broker.submitted) == len(orders(engine)) == 1
    clock["now"] = RUN_AT + timedelta(days=1)
    result = runner.tick()
    assert result["details"]["last_run"]["checked_at"] == clock["now"].isoformat()
    assert result["details"]["next_run_at"] == "2026-11-11T14:35:00+00:00"


def test_existing_advisory_lock_degrades_without_broker_construction(engine):
    class HeldLock:
        def __init__(self, _engine):
            pass

        def acquire(self):
            return False

        def release(self):
            pytest.fail("An unacquired lock must not be released")

    runner, broker, calls = service(engine, lock_factory=HeldLock)
    result = runner.tick()
    assert result["state"] == "error" and result["error_class"] == "mac01_lock_held"
    assert broker.account_calls == 0 and calls == []


def test_owner_pause_keeps_account_health_but_blocks_then_resumes_strategy(engine):
    clock = {"now": RUN_AT}
    set_owner_paused(engine, True)
    runner, broker, _calls = service(engine, clock=lambda: clock["now"])
    result = runner.tick()
    assert result["state"] == "connected" and result["details"]["owner_paused"] is True
    assert result["details"]["submission_enabled"] is False and broker.submitted == []
    set_owner_paused(engine, False)
    clock["now"] += timedelta(seconds=60)
    assert runner.tick()["details"]["last_run"]["decision"] == "SUBMITTED"


@pytest.mark.parametrize("flag", ["paused", "kill_switch"])
def test_original_mac01_pause_and_kill_switch_are_respected(engine, flag):
    Ledger(engine).set_flags(**{flag: True})
    runner, broker, _calls = service(engine)
    result = runner.tick()
    assert result["state"] == "connected" and result["details"]["strategy_paused"] is True
    assert result["details"]["submission_enabled"] is False and broker.submitted == []


def test_account_block_is_verified_without_strategy_submission(engine):
    runner, broker, _calls = service(
        engine, broker=FakeBroker(account_snapshot=account(trading_blocked=True))
    )
    result = runner.tick()
    assert result["state"] == "connected" and result["trading_blocked"] is True
    assert result["details"]["submission_enabled"] is False and broker.submitted == []


def test_pause_committed_during_strategy_planning_is_rechecked_at_submit(engine):
    broker = FakeBroker()
    previous = broker.asset_flags

    def pause_before_submission(symbol):
        set_owner_paused(engine, True)
        return previous(symbol)

    broker.asset_flags = pause_before_submission
    runner, broker, _calls = service(engine, broker=broker)
    result = runner.tick()
    assert broker.submitted == []
    assert result["details"]["last_run"]["decision"] == "REJECTED"
    assert result["details"]["owner_paused"] is True
    assert orders(engine)[0].status == "rejected"


def test_missing_shared_control_row_allows_health_but_never_submission(engine):
    with Session(engine) as db:
        db.delete(db.get(PaperAccountRow, "paper-v1"))
        db.commit()
    runner, broker, _calls = service(engine)
    result = runner.tick()
    assert result["state"] == "connected" and result["details"]["control_initialized"] is False
    assert result["details"]["owner_paused"] is None and broker.submitted == []


def test_submission_guard_rejects_other_symbols_live_mode_and_dry_run(engine):
    broker = FakeBroker()
    guarded = PaperOnlyBroker(broker, engine, submit_enabled=True, stopped=lambda: False)
    with pytest.raises(BrokerRejected):
        guarded.submit_order(SimpleNamespace(symbol="NVDA"))
    request = OrderRequest(
        symbol="AAPL", side="buy", client_order_id="mac01-paper-test", notional=Decimal("100.00")
    )
    broker.mode = "live"
    with pytest.raises(BrokerRejected):
        guarded.submit_order(request)
    broker.mode = "paper"
    dry = PaperOnlyBroker(broker, engine, submit_enabled=False, stopped=lambda: False)
    with pytest.raises(BrokerRejected):
        dry.submit_order(request)
    assert broker.submitted == []


def test_graceful_stop_wait_is_interruptible_and_never_a_five_minute_sleep():
    calls = []

    class Stop:
        stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, timeout):
            assert timeout <= 1
            self.stopped = True

    serve(SimpleNamespace(tick=lambda: calls.append("tick")), Stop())
    assert calls == ["tick"]


def test_busy_control_fails_before_submission_without_database_error_details(engine, monkeypatch):
    broker = FakeBroker()
    guarded = PaperOnlyBroker(broker, engine, submit_enabled=True, stopped=lambda: False)

    def unavailable(*_args, **_kwargs):
        raise OperationalError("select", {}, Exception("sensitive-database-detail"))

    monkeypatch.setattr(paper_service, "_flags", unavailable)
    request = OrderRequest(
        symbol="AAPL", side="buy", client_order_id="mac01-paper-test", notional=Decimal("100.00")
    )
    with pytest.raises(BrokerRejected) as caught:
        guarded.submit_order(request)
    assert caught.value.status_code == 409
    assert "sensitive-database-detail" not in str(caught.value)
    assert broker.submitted == []


def test_main_refuses_live_config_before_database_or_broker(monkeypatch, caplog):
    monkeypatch.setattr(paper_service, "load_config", lambda _path: config(mode="live"))
    monkeypatch.setattr(paper_service, "TradingEnvironment", lambda **_kwargs: paper_env())

    def forbidden(*_args, **_kwargs):
        pytest.fail("Non-paper startup must stop before database or client construction")

    monkeypatch.setattr(paper_service, "create_engine", forbidden)
    monkeypatch.setattr(paper_service, "build_clients", forbidden)
    # Scratch migrations disable existing loggers; the daemon must re-enable
    # its logger. Capture locally because JSON logging stops parent propagation.
    monkeypatch.setattr(paper_service.logger, "disabled", True)
    paper_service.logger.addHandler(caplog.handler)
    try:
        assert paper_service.main([]) == 2
        assert paper_service.logger.disabled is False
    finally:
        paper_service.logger.removeHandler(caplog.handler)
    assert "UnsafeConfiguration" in caplog.text
