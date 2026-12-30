"""Separate paper-only MAC-01 process; never imported by the API or research worker.

Account verification runs every minute. The original AAPL daily SMA20/50 engine
runs once on startup and subsequently five minutes after the official session
open. It shares the CLI's lock, ledger, idempotency keys and risk controls.
Health contains no account identifiers, credentials, balances or order IDs.
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from veytrix_api.models import Mac01StateRow, PaperAccountRow, PaperBrokerStatusRow
from veytrix_api.settings import get_settings
from veytrix_quant.mac01.alpaca_trading import BrokerRejected
from veytrix_quant.mac01.config import (
    REPO_ROOT,
    Mac01Config,
    MissingCredentials,
    TradingEnvironment,
    UnsafeConfiguration,
    credentials_for,
    load_config,
)
from veytrix_quant.mac01.data import NEW_YORK
from veytrix_quant.mac01.engine import Mac01Engine, RunResult
from veytrix_quant.mac01.ledger import STATE_ID, AdvisoryLock, Ledger
from veytrix_quant.mac01.logs import configure
from veytrix_quant.mac01.schedule import next_run_at

DEFAULT_CONFIG = REPO_ROOT / "config" / "mac-01-paper-hosted.yaml"
HEALTH_INTERVAL = timedelta(seconds=60)
logger = logging.getLogger("veytrix.mac01.paper_service")
ACCOUNT_STATES = frozenset(
    {
        "ACTIVE",
        "ONBOARDING",
        "SUBMITTED",
        "SUBMISSION_FAILED",
        "ACTION_REQUIRED",
        "APPROVAL_PENDING",
        "APPROVED",
        "REJECTED",
        "ACCOUNT_CLOSED",
        "DISABLED",
        "UNKNOWN",
    }
)
DECISIONS = frozenset(
    {
        "SUBMITTED",
        "NO_ACTION",
        "BLOCKED",
        "ERROR",
        "DATA_BLOCKED",
        "DRY_RUN",
        "UNCONFIRMED",
        "REJECTED",
    }
)


def assert_paper_config(config: Mac01Config, env: TradingEnvironment) -> None:
    """Refuse an unsafe mode before construction of any broker or data client."""
    if (
        config.mode != "paper"
        or config.live_enabled
        or config.symbol != "AAPL"
        or config.fast_period != 20
        or config.slow_period != 50
        or config.timeframe != "1d"
        or not config.long_only
        or config.allow_short_selling
        or config.max_notional_per_trade > Decimal(100)
        or config.max_position_notional > Decimal(100)
        or config.max_orders_per_day > 2
        or config.daily_loss_cutoff_usd > Decimal(20)
        or config.data_feed != "iex"
    ):
        raise UnsafeConfiguration("The hosted service accepts only bounded AAPL paper SMA20/50.")
    if any(
        secret is not None and secret.get_secret_value().strip()
        for secret in (env.live_api_key, env.live_secret_key, env.live_confirm)
    ):
        raise UnsafeConfiguration("Live credentials and live confirmation are not allowed here.")


def build_clients(config: Mac01Config, key: str, secret: str):
    # Only the existing adapter modules import alpaca-py or choose its base URLs.
    from veytrix_quant.mac01.alpaca_data import AlpacaMarketData
    from veytrix_quant.mac01.alpaca_trading import AlpacaTradingBroker

    if config.mode != "paper" or config.live_enabled:
        raise UnsafeConfiguration("A non-paper client cannot be constructed by this service.")
    broker = AlpacaTradingBroker(key, secret, "paper")
    data = AlpacaMarketData(key, secret, feed="iex")
    return broker, data, broker


def error_class(exc: Exception) -> str:
    if isinstance(exc, BrokerRejected):
        code = exc.status_code
        return f"HTTP_{code}" if isinstance(code, int) and 100 <= code <= 599 else "BrokerRejected"
    name = type(exc).__name__
    return name if name.isidentifier() and len(name) <= 64 else "provider_error"


def _flags(db: Session, *, lock: bool = False) -> tuple[bool | None, bool]:
    query = select(PaperAccountRow).where(PaperAccountRow.id == "paper-v1")
    owner = db.scalar(query.with_for_update(nowait=True) if lock else query)
    state_query = select(Mac01StateRow).where(Mac01StateRow.id == STATE_ID)
    state = db.scalar(state_query.with_for_update(nowait=True) if lock else state_query)
    # Until the shared control row exists, there is no row to serialize against
    # an owner pause. Health still runs, but submission must remain unavailable.
    return (bool(owner.paused) if owner is not None else None), bool(
        state and (state.paused or state.kill_switch)
    )


class PaperOnlyBroker:
    """The engine sees only AAPL operations and a final owner-pause gate."""

    mode = "paper"

    def __init__(
        self, broker, engine: Engine, *, submit_enabled: bool, stopped: Callable[[], bool]
    ):
        if broker.mode != "paper":
            raise UnsafeConfiguration("Paper broker mode mismatch.")
        self._broker = broker
        self._engine = engine
        self._submit_enabled = submit_enabled
        self._stopped = stopped

    @staticmethod
    def _symbol(symbol: str) -> None:
        if symbol != "AAPL":
            raise BrokerRejected(403, "The paper service manages only AAPL.")

    def get_account(self):
        return self._broker.get_account()

    def get_position(self, symbol):
        self._symbol(symbol)
        result = self._broker.get_position(symbol)
        if result is not None:
            self._symbol(result.symbol)
        return result

    def asset_flags(self, symbol):
        self._symbol(symbol)
        return self._broker.asset_flags(symbol)

    def list_open_orders(self, symbol):
        self._symbol(symbol)
        result = self._broker.list_open_orders(symbol)
        for order in result:
            self._symbol(order.symbol)
        return result

    def get_order_by_client_order_id(self, client_order_id):
        if not client_order_id.startswith("mac01-paper-"):
            raise BrokerRejected(403, "Only recorded MAC-01 paper orders can be reconciled.")
        result = self._broker.get_order_by_client_order_id(client_order_id)
        if result is not None:
            self._symbol(result.symbol)
        return result

    def submit_order(self, request):
        self._symbol(request.symbol)
        if (
            not self._submit_enabled
            or self._broker.mode != "paper"
            or not request.client_order_id.startswith("mac01-paper-")
            or request.type != "market"
            or request.time_in_force != "day"
            or request.side not in {"buy", "sell"}
            or (
                request.side == "buy"
                and (request.notional is None or request.notional > Decimal(100))
            )
        ):
            raise BrokerRejected(403, "Paper service submission guard refused the request.")
        # Serialize with the owner's control write. A committed pause is observed
        # before any subsequent submit; already in-flight requests cannot be undone.
        with Session(self._engine) as db, db.begin():
            try:
                owner_paused, strategy_paused = _flags(db, lock=True)
            except DBAPIError:
                # A busy control row or database outage fails before the network
                # request. Never wait indefinitely behind another transaction.
                raise BrokerRejected(409, "Paper control is temporarily unavailable.") from None
            if owner_paused is not False or strategy_paused or self._stopped():
                raise BrokerRejected(403, "Paper service submissions are paused.")
            return self._broker.submit_order(request)


class PaperService:
    def __init__(
        self,
        engine: Engine,
        config: Mac01Config,
        env: TradingEnvironment,
        *,
        dry_run: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        clients_factory: Callable = build_clients,
        lock_factory: Callable = AdvisoryLock,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        assert_paper_config(config, env)
        self.engine, self.config, self.env = engine, config, env
        self.dry_run, self.clock = dry_run, clock
        self.clients_factory, self.lock_factory = clients_factory, lock_factory
        self.stopped = stopped
        self.clients = None
        self.next_check_at: datetime | None = None
        self.next_run_at: datetime | None = None
        self.run_pending = True
        self.last_run: dict | None = None
        self.last_status: dict | None = None

    def _write(
        self,
        now: datetime,
        state: str,
        *,
        account=None,
        error: str | None = None,
        owner_paused: bool | None = None,
        strategy_paused: bool = False,
    ) -> dict:
        status = (
            account.status if account is not None and account.status in ACCOUNT_STATES else None
        )
        if account is not None and status is None:
            status = "UNKNOWN"
        blocked = (
            bool(account.trading_blocked or account.account_blocked)
            if account is not None
            else None
        )
        details = {
            "strategy_id": "MAC-01",
            "strategy_version": self.config.strategy_version,
            "symbol": "AAPL",
            "mode": "paper",
            "live_execution": False,
            # The API reads this effective configuration without importing the
            # runner. Account identifiers never enter the public health record.
            "config": self.config.model_dump(mode="json", exclude={"expected_account_number"}),
            "submission_enabled": bool(
                self.config.submit_orders
                and not self.dry_run
                and owner_paused is False
                and not strategy_paused
                and not self.config.kill_switch
                and status == "ACTIVE"
                and blocked is False
                and error is None
            ),
            "dry_run": self.dry_run or not self.config.submit_orders,
            "owner_paused": owner_paused,
            "control_initialized": owner_paused is not None,
            "strategy_paused": strategy_paused or self.config.kill_switch,
            "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
            "last_run": self.last_run,
            "health_interval_seconds": 60,
        }
        values = dict(
            id="alpaca-paper",
            state=state,
            checked_at=now,
            account_status=status,
            trading_blocked=blocked,
            error_class=error,
            details=details,
        )
        if self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        with Session(self.engine) as db, db.begin():
            statement = insert(PaperBrokerStatusRow).values(**values)
            db.execute(statement.on_conflict_do_update(index_elements=["id"], set_=values))
        self.last_status = {**values, "checked_at": now.isoformat()}
        return self.last_status

    def tick(self) -> dict | None:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Paper service requires an aware clock.")
        now = now.astimezone(UTC)
        if self.stopped() or (self.next_check_at is not None and now < self.next_check_at):
            return self.last_status
        self.next_check_at = now + HEALTH_INTERVAL
        assert_paper_config(self.config, self.env)
        try:
            key, secret = credentials_for(self.config, self.env)
        except MissingCredentials:
            return self._write(now, "not_configured", error="missing_paper_credentials")
        except UnsafeConfiguration:
            return self._write(now, "error", error="paper_credentials_refused")
        lock = self.lock_factory(self.engine)
        if not lock.acquire():
            return self._write(now, "error", error="mac01_lock_held")
        try:
            try:
                if self.clients is None:
                    self.clients = self.clients_factory(self.config, key, secret)
                raw_broker, market_data, calendar = self.clients
                broker = PaperOnlyBroker(
                    raw_broker,
                    self.engine,
                    submit_enabled=self.config.submit_orders and not self.dry_run,
                    stopped=self.stopped,
                )
                account = broker.get_account()
            except Exception as exc:
                self.clients = None
                return self._write(now, "disconnected", error=error_class(exc))
            with Session(self.engine) as db:
                owner_paused, strategy_paused = _flags(db)
            if self.next_run_at is None or now >= self.next_run_at:
                self.run_pending = True
                today = now.astimezone(NEW_YORK).date()
                try:
                    self.next_run_at = next_run_at(
                        calendar.sessions(today, today + timedelta(days=10)), now
                    )
                    if self.next_run_at is None:
                        raise ValueError("No upcoming official session.")
                    self.next_run_at = self.next_run_at.astimezone(UTC)
                except Exception:
                    return self._write(
                        now,
                        "connected",
                        account=account,
                        error="calendar_unavailable",
                        owner_paused=owner_paused,
                        strategy_paused=strategy_paused,
                    )
            if (
                self.run_pending
                and account.status == "ACTIVE"
                and not account.trading_blocked
                and not account.account_blocked
                and owner_paused is False
                and not strategy_paused
                and not self.config.kill_switch
                and not self.stopped()
            ):
                result: RunResult = Mac01Engine(
                    self.config,
                    broker,
                    market_data,
                    calendar,
                    Ledger(self.engine, clock=self.clock),
                    submit_flag=not self.dry_run,
                    env=self.env,
                    clock=self.clock,
                    secrets=self.env.secrets(),
                ).run()
                self.run_pending = False
                self.last_run = {
                    "status": result.status
                    if result.status in {"ok", "blocked", "refused", "error"}
                    else "error",
                    "decision": result.decision if result.decision in DECISIONS else "UNKNOWN",
                    "session_date": result.session_date.isoformat()
                    if isinstance(result.session_date, date)
                    else None,
                    "checked_at": now.isoformat(),
                }
                with Session(self.engine) as db:
                    owner_paused, strategy_paused = _flags(db)
            return self._write(
                now,
                "connected",
                account=account,
                owner_paused=owner_paused,
                strategy_paused=strategy_paused,
            )
        finally:
            lock.release()


def serve(service: PaperService, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            service.tick()
        except Exception as exc:
            # Database/migration outages must not leak a DSN or crash-loop.
            logger.warning(
                "paper service check unavailable", extra={"error_class": error_class(exc)}
            )
        stop.wait(1.0)


def _configure_logging(secrets: tuple[str, ...] = ()) -> None:
    # An in-process migration can disable existing loggers. Service startup owns
    # its logging explicitly, including safe failures before credentials load.
    parent = configure(secrets=secrets)
    parent.disabled = False
    logger.disabled = False
    logger.setLevel(logging.INFO)
    logger.propagate = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Strict paper-only MAC-01 daemon")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    _configure_logging()
    try:
        config = load_config(args.config)
        env = TradingEnvironment(_env_file=None)
        assert_paper_config(config, env)
        settings = get_settings()
    except Exception as exc:
        logger.error("paper service configuration refused (%s)", error_class(exc))
        return 2
    _configure_logging(secrets=env.secrets())
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    engine = create_engine(
        settings.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 5}
    )
    try:
        service = PaperService(engine, config, env, dry_run=args.dry_run, stopped=stop.is_set)
        if args.once:
            try:
                service.tick()
            except Exception as exc:
                logger.warning("paper service check unavailable (%s)", error_class(exc))
                return 1
        else:
            serve(service, stop)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
