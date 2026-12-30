"""Recurring roles use a migrated local database and the real simulated book."""

from __future__ import annotations

import ast
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from veytrix_api import paper_book, paper_jobs, worker
from veytrix_api.models import (
    AgentPresenceRow,
    AgentRow,
    DeskRunRow,
    PaperAccountRow,
    PaperAnalysisRow,
    PaperDeskRow,
    PaperEventRow,
    PaperFillRow,
    PaperTradeRow,
    ResearchTaskRow,
    SourceEventRow,
)
from veytrix_market.equity_bars import PaperDataUnavailable
from veytrix_market.paper_analysis import Bar

NOW = datetime(2026, 12, 30, 16, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[1]
JOB_KINDS = frozenset(job.kind for job in paper_jobs.JOBS)


@pytest.fixture(scope="module")
def engine():
    result = create_engine(scratch_database("veytrix_paper_jobs_test"))
    yield result
    result.dispose()


@pytest.fixture()
def db(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection) as session:
            yield session
        transaction.rollback()


@dataclass
class Feed:
    now: datetime = NOW
    unavailable: set[str] = field(default_factory=set)
    calls: list[tuple[str, str]] = field(default_factory=list)

    def __call__(self, symbol: str, timeframe: str) -> tuple[Bar, ...]:
        self.calls.append((symbol, timeframe))
        if symbol in self.unavailable:
            raise PaperDataUnavailable("missing_alpaca_paper_keys")
        if timeframe == "5Min":
            end = self.now.replace(minute=self.now.minute // 5 * 5, second=0, microsecond=0)
            step = timedelta(minutes=5)
        else:
            end = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
            step = timedelta(days=1)
        # Flat fixture candles are observations, never an eligible setup.
        return tuple(
            Bar(
                start=end - step * (60 - index),
                open=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100"),
                volume=Decimal("1000"),
            )
            for index in range(60)
        )


def _seed_sec(db: Session) -> None:
    db.add(
        SourceEventRow(
            id=uuid.uuid4(),
            title="AAPL Apple 8-K filed 2026-12-29",
            source="https://www.sec.gov/Archives/edgar/data/320193/fixture.htm",
            event_time=NOW - timedelta(days=1),
            first_public_at=NOW - timedelta(days=1),
            recorded_at=NOW - timedelta(hours=1),
        )
    )
    db.flush()


def _runs(db: Session) -> dict[str, PaperDeskRow]:
    return {row.agent_code: row for row in db.scalars(select(PaperDeskRow))}


def _events(db: Session, kinds: set | frozenset) -> list[PaperEventRow]:
    return list(db.scalars(select(PaperEventRow).where(PaperEventRow.event_type.in_(kinds))))


def test_all_ten_roles_store_actual_outputs_and_truthful_presence(db: Session) -> None:
    _seed_sec(db)
    feed = Feed()
    done = paper_jobs.cycle(db, feed, worker_id="fixture-worker", now=NOW)
    assert set(done) == paper_jobs.CODES
    assert len(feed.calls) == 5  # Dayvid and Nyx share the same fetched BTC window.
    assert len(_events(db, JOB_KINDS)) == 10
    assert len(_events(db, {"book_cycle"})) == 1
    assert db.scalar(select(func.count()).select_from(PaperAnalysisRow)) == 6
    assert db.scalar(select(func.count()).select_from(PaperTradeRow)) == 0
    assert db.scalar(select(func.count()).select_from(PaperFillRow)) == 0
    rows = _runs(db)
    assert set(rows) == paper_jobs.CODES
    assert rows["DEFI-01"].state == rows["FUTURES-01"].state == "blocked"
    assert rows["FUTURES-01"].block_reason == "no_futures_or_forex_provider"
    assert rows["DEFI-01"].block_reason == "no_defi_pool_provider"
    assert "metadata" in rows["RESEARCH-01"].latest_summary
    assert "not filing text" in rows["RESEARCH-01"].latest_summary
    assert "Crypto intraday" in rows["DAY-01"].latest_summary
    assert rows["STOCK-01"].data_at == NOW.replace(hour=0) - timedelta(days=1)
    for code in paper_jobs.CODES - {"DEFI-01", "FUTURES-01"}:
        assert rows[code].state == "idle"
        assert rows[code].last_success_at == NOW
        assert db.get(DeskRunRow, code).state == "active"
        assert db.get(AgentPresenceRow, code).lifecycle == "idle"
    assert db.get(AgentPresenceRow, "FUTURES-01").lifecycle == "blocked"
    assert all(event.details.get("model_called") is False for event in _events(db, JOB_KINDS))


def test_due_times_survive_refresh_and_unchanged_daily_candles(db: Session) -> None:
    feed = Feed()
    paper_jobs.cycle(db, feed, worker_id="first", now=NOW)
    first_analysis = db.scalar(
        select(PaperAnalysisRow).where(PaperAnalysisRow.agent_code == "STOCK-01")
    )
    original_created_at = first_analysis.created_at
    assert paper_jobs.cycle(db, feed, worker_id="second", now=NOW + timedelta(seconds=2)) == []
    assert len(feed.calls) == 5
    assert len(_events(db, {"book_cycle"})) == 1
    assert db.get(PaperDeskRow, "STOCK-01").heartbeat_at == NOW + timedelta(seconds=2)
    # Re-read durable rows through a fresh ORM identity map, as a new worker would.
    db.flush()
    db.expunge_all()
    later = NOW + timedelta(minutes=4)
    feed.now = later
    done = paper_jobs.cycle(db, feed, worker_id="restarted", now=later)
    assert len(done) == 7
    assert not {"RESEARCH-01", "DEFI-01", "FUTURES-01"}.intersection(done)
    assert len(_events(db, {"book_cycle"})) == 2
    assert (
        db.scalar(
            select(PaperAnalysisRow).where(PaperAnalysisRow.agent_code == "STOCK-01")
        ).created_at
        == original_created_at
    )
    assert db.get(PaperDeskRow, "STOCK-01").state == "idle"
    assert db.get(PaperDeskRow, "STOCK-01").last_success_at == later
    assert db.get(PaperDeskRow, "RESEARCH-01").next_run_at == NOW + timedelta(seconds=900)
    feed.now = NOW + timedelta(seconds=900)
    assert len(paper_jobs.cycle(db, feed, worker_id="restarted", now=feed.now)) == 10


def test_paused_and_disabled_desks_do_not_run_and_resume_is_immediate(db: Session) -> None:
    stock = db.scalar(select(AgentRow).where(AgentRow.code == "STOCK-01"))
    crypto = db.scalar(select(AgentRow).where(AgentRow.code == "CRYPTO-01"))
    stock.status, crypto.status = "paused", "disabled"
    feed = Feed()
    done = paper_jobs.cycle(db, feed, worker_id="fixture", now=NOW)
    assert "STOCK-01" not in done and "CRYPTO-01" not in done
    assert db.get(PaperDeskRow, "STOCK-01").state == "paused"
    assert db.get(PaperDeskRow, "CRYPTO-01").block_reason == "registry_disabled"
    assert db.get(PaperDeskRow, "STOCK-01").latest_result_id is None
    stock.status = crypto.status = "enabled"
    done = paper_jobs.cycle(db, feed, worker_id="fixture", now=NOW + timedelta(seconds=2))
    assert set(done) == {"STOCK-01", "CRYPTO-01"}
    assert db.get(PaperDeskRow, "STOCK-01").state == "idle"
    assert len(_events(db, {"book_cycle"})) == 1


def test_another_worker_cannot_repeat_the_locked_cycle(db: Session, engine) -> None:
    assert db.scalar(select(func.pg_try_advisory_xact_lock(paper_jobs.CYCLE_LOCK_KEY))) is True
    with Session(engine) as other:
        feed = Feed()
        assert paper_jobs.cycle(other, feed, worker_id="other", now=NOW) == []
        assert feed.calls == []
        assert other.scalar(select(func.count()).select_from(PaperEventRow)) == 0


def test_missing_equities_and_partial_crypto_are_blocked(db: Session) -> None:
    feed = Feed(unavailable={"AAPL", "SPY", "ETH/USD"})
    paper_jobs.cycle(db, feed, worker_id="fixture", now=NOW)
    rows = _runs(db)
    assert rows["STOCK-01"].state == rows["ETF-01"].state == "blocked"
    assert rows["STOCK-01"].last_success_at is None
    assert rows["CRYPTO-01"].block_reason == "partial_market_data"
    assert "Reviewed 2 of 3" in rows["CRYPTO-01"].latest_summary
    assert rows["DAY-01"].state == "idle"
    assert db.scalar(select(func.count()).select_from(PaperTradeRow)) == 0
    report = db.get(PaperEventRow, rows["STOCK-01"].latest_result_id)
    assert report.details["analyses"][0]["status"] == "unavailable"
    assert "missing alpaca paper keys" in report.details["analyses"][0]["summary"]


def test_book_failure_rolls_back_partial_work_and_has_bounded_retry(
    db: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = []

    def fail(session, _feeds, now):
        calls.append(now)
        paper_book.account_row(session, now)
        session.flush()
        raise ValueError("sensitive mock response must not be logged")

    monkeypatch.setattr(paper_book, "cycle_book", fail)
    paper_jobs.cycle(db, None, worker_id="fixture", now=NOW)
    assert db.get(PaperAccountRow, paper_book.ACCOUNT_ID) is None
    for code in {*paper_jobs.MARKET_SYMBOLS, "RISK-01", "TREASURY-01"}:
        assert db.get(PaperDeskRow, code).state == "failed"
    assert db.get(PaperDeskRow, "SUPERVISOR-01").state == "idle"
    book_event = _events(db, {"book_cycle"})[0]
    assert book_event.details["error_class"] == "ValueError"
    assert "sensitive mock" not in json.dumps(book_event.details) + caplog.text
    assert paper_jobs.cycle(db, None, worker_id="fixture", now=NOW + timedelta(seconds=2)) == []
    assert len(calls) == 1
    paper_jobs.cycle(db, None, worker_id="fixture", now=NOW + timedelta(seconds=60))
    assert len(calls) == 2


def test_one_role_failure_does_not_fabricate_success_or_stop_other_roles(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_db):
        raise ValueError("sensitive fixture")

    monkeypatch.setattr(paper_jobs, "_research", fail)
    paper_jobs.cycle(db, Feed(), worker_id="fixture", now=NOW)
    failed = db.get(PaperDeskRow, "RESEARCH-01")
    assert failed.state == "failed" and failed.last_success_at is None
    assert failed.next_run_at == NOW + timedelta(seconds=900)
    assert db.get(PaperDeskRow, "RISK-01").state == "idle"
    assert db.get(PaperDeskRow, "TREASURY-01").state == "idle"


def test_unavailable_valuation_never_becomes_zero_or_success() -> None:
    account = {
        "cash": "100",
        "fees": "1",
        "positions": [{}],
        "fills": [],
        "reconciliation_ok": True,
        "marks_fresh": False,
        "paused": False,
        "pnl_available": False,
        "pnl_unavailable_reason": "marks_unavailable_or_stale",
        "equity": "999",
        "realized_pnl": "999",
        "unrealized_pnl": "999",
        "risk": {"halted": True, "reason": "marks_unavailable_or_stale"},
    }
    risk = paper_jobs._risk(account, NOW)
    treasury = paper_jobs._treasury(account, NOW)
    assert risk.state == treasury.state == "blocked"
    for name in ("equity", "realized_pnl", "unrealized_pnl"):
        assert treasury.details[name] is None


def test_newest_research_task_controls_legacy_presence(db: Session) -> None:
    for status, created_at in (("failed", NOW - timedelta(days=1)), ("queued", NOW)):
        db.add(
            ResearchTaskRow(
                id=uuid.uuid4(),
                assignee_code="RESEARCH-01",
                assigned_by="SUPERVISOR-01",
                subject="Fixture",
                instruction="Review stored fixture metadata.",
                status=status,
                kind="research",
                created_at=created_at,
                updated_at=created_at,
            )
        )
    db.flush()
    worker.beat_floor(db, "fixture")
    assert db.get(AgentPresenceRow, "RESEARCH-01").lifecycle == "queued"


def test_chat_report_uses_typed_schedule_metadata_without_forwarding_results(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from veytrix_api.comms import work

    monkeypatch.setattr(work, "_now", lambda: NOW)
    paper_jobs.cycle(db, Feed(), worker_id="fixture", now=NOW)
    row = db.get(PaperDeskRow, "CRYPTO-01")
    row.latest_summary = "PRIVATE_RESULT_SENTINEL price 123456.789"
    report = work.report(db, "CRYPTO-01")
    assert "Recurring job: crypto market analysis" in report.content
    assert "No task is assigned to me" not in report.content
    assert report.meta["paper_job"]["state"] == "idle"
    assert report.meta["paper_job"]["heartbeat_fresh"] is True
    assert any(citation.source == "paper_desks" for citation in report.citations)
    assert "PRIVATE_RESULT_SENTINEL" not in report.content + json.dumps(report.meta)
    assert "123456.789" not in report.content + json.dumps(report.meta)
    monkeypatch.setattr(work, "_now", lambda: NOW + timedelta(seconds=31))
    assert work.report(db, "CRYPTO-01").meta["paper_job"]["state"] == "idle"
    monkeypatch.setattr(work, "_now", lambda: NOW + timedelta(seconds=120))
    assert work.report(db, "CRYPTO-01").meta["paper_job"]["heartbeat_fresh"] is True
    monkeypatch.setattr(work, "_now", lambda: NOW + timedelta(seconds=121))
    assert work.report(db, "CRYPTO-01").meta["paper_job"]["state"] == "offline"


@pytest.mark.parametrize("enabled", [False, True])
def test_worker_feature_gate_skips_legacy_crypto_fills_only_when_enabled(
    enabled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    logs = []

    class FakeSession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def commit(self):
            calls.append("commit")

    monkeypatch.setattr(worker, "Session", FakeSession)
    monkeypatch.setattr(
        worker, "get_settings", lambda: SimpleNamespace(paper_desks_enabled=enabled)
    )
    monkeypatch.setattr(worker, "drain", lambda *_args, **_kwargs: calls.append("research"))
    monkeypatch.setattr(worker, "_cycle_desks", lambda *_args: calls.append("legacy"))

    def paper_cycle(*_args, **_kwargs):
        calls.append("paper")
        return ["SUPERVISOR-01"]

    monkeypatch.setattr(paper_jobs, "cycle", paper_cycle)
    monkeypatch.setattr(
        worker, "logger", SimpleNamespace(info=lambda *args, **kwargs: logs.append((args, kwargs)))
    )
    feeds = worker.Feeds(filings=lambda _db: calls.append("filings"))
    worker.run_cycle(None, "fixture", feeds)
    assert calls == (
        ["research", "filings", "paper", "commit"] if enabled else ["research", "legacy", "filings"]
    )
    assert len(logs) == int(enabled)
    if enabled:
        assert logs[0][1]["extra"]["completed_reviews"] == 1
        assert logs[0][1]["extra"]["execution_permitted"] is False


def test_jobs_have_no_model_broker_or_swap_execution_dependencies() -> None:
    tree = ast.parse((ROOT / "services/api/veytrix_api/paper_jobs.py").read_text())
    banned = ("veytrix_quant", "veytrix_ai", "alpaca", "claude_provider", "comms")
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
    assert not [module for module in imports if any(name in module.split(".") for name in banned)]
