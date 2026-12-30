"""Forward simulation invariants on an isolated, migrated Postgres database."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from veytrix_api.main import create_app
from veytrix_api.models import AgentRow, PaperAnalysisRow, PaperTradeRow
from veytrix_api.paper_book import account_row, account_snapshot, cycle_book
from veytrix_api.settings import Settings
from veytrix_market.paper_analysis import Bar

D = Decimal
NOW = datetime(2026, 12, 30, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def database_url():
    return scratch_database("veytrix_paper_book_test")


@pytest.fixture()
def db(database_url):
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
        session.rollback()
    engine.dispose()


def bar(start, *, close="100", low="99", high="101", open_="100"):
    return Bar(start, D(open_), D(high), D(low), D(close), D("10"))


class Feed:
    def __init__(self):
        self.bars = tuple(bar(NOW - timedelta(minutes=5 * i)) for i in range(53, 0, -1))

    def __call__(self, symbol, _timeframe):
        if symbol != "BTC/USD":
            raise ValueError("not configured")
        return self.bars

    def advance(self, **kwargs):
        self.bars = self.bars + (bar(self.bars[-1].start + timedelta(minutes=5), **kwargs),)


@pytest.fixture()
def eligible(monkeypatch):
    # Analysis logic has separate fixtures; these tests exercise accounting and sequencing.
    def result(bars, **_kwargs):
        return {
            "status": "eligible",
            "summary": "A synthetic test setup is eligible.",
            "entry": "100",
            "stop": "98",
            "target": "105",
            "source_id": "test-fixture",
            "as_of": bars[-1].start.isoformat(),
        }

    monkeypatch.setattr("veytrix_api.paper_book.analyze", result)


def opened(db, eligible):
    feed = Feed()
    first = cycle_book(db, feed, NOW)
    assert first["account"]["fills_count"] == 0  # No past trades at first boot.
    feed.advance()
    second = cycle_book(db, feed, NOW + timedelta(minutes=5))
    assert second["account"]["fills_count"] == 1
    return feed, second["account"]


def test_entry_requires_later_candle_and_replay_is_idempotent(db, eligible):
    feed, snapshot = opened(db, eligible)
    assert D(snapshot["cash"]) >= 0
    assert len(snapshot["positions"]) == 1  # Dayvid observes, Nyx owns this shared position.
    position = snapshot["positions"][0]
    assert D(position["quantity"]) * D(position["entry_price"]) <= D("1000")
    assert D(snapshot["fees"]) > 0
    assert snapshot["reconciliation_ok"] is True
    assert snapshot["equity"] == str(D(snapshot["cash"]) + D(snapshot["market_value"]))
    cycle_book(db, feed, NOW + timedelta(minutes=6))
    assert len(list(db.scalars(select(PaperTradeRow)))) == 1


def test_stop_wins_ambiguous_candle_and_net_pnl_reconciles(db, eligible):
    feed, initial = opened(db, eligible)
    feed.advance(low="97", high="106", close="101")
    result = cycle_book(db, feed, NOW + timedelta(minutes=10))["account"]
    assert result["positions"] == []
    assert result["fills_count"] == 2
    sale = next(f for f in result["fills"] if f["side"] == "sell")
    assert sale["reason"] == "stop_first_ambiguous_bar"
    assert D(sale["price"]) < D("98")
    assert D(result["realized_pnl"]) < 0
    assert D(result["cash"]) == D(result["starting_cash"]) + D(result["realized_pnl"])
    assert D(result["fees"]) > D(initial["fees"])
    assert result["reconciliation_ok"]
    cycle_book(db, feed, NOW + timedelta(minutes=10))
    assert len(list(db.scalars(select(PaperTradeRow)))) == 2


def test_pause_blocks_entries_but_preserves_protective_exits(db, eligible):
    feed = Feed()
    cycle_book(db, feed, NOW)
    account_row(db, NOW).paused = True
    feed.advance()
    result = cycle_book(db, feed, NOW + timedelta(minutes=5))
    assert result["account"]["fills"] == []
    assert result["account"]["risk"]["reason"] == "owner_paused"


def test_existing_position_can_stop_while_new_entries_paused(db, eligible):
    feed, _ = opened(db, eligible)
    account_row(db, NOW).paused = True
    feed.advance(low="94", open_="95", close="96", high="97")
    result = cycle_book(db, feed, NOW + timedelta(minutes=10))["account"]
    sale = next(f for f in result["fills"] if f["side"] == "sell")
    assert D(sale["price"]) < D("95")  # Gap is worse than the planned stop.
    assert result["positions"] == [] and result["paused"]


def test_disabled_desk_cannot_open_a_pending_candidate(db, eligible):
    feed = Feed()
    cycle_book(db, feed, NOW)
    db.scalar(select(AgentRow).where(AgentRow.code == "CRYPTO-01")).status = "paused"
    feed.advance()
    assert cycle_book(db, feed, NOW + timedelta(minutes=5))["account"]["fills"] == []


def test_stale_mark_hides_pnl_and_halts_new_entries(db, eligible):
    opened(db, eligible)
    result = account_snapshot(db, NOW + timedelta(hours=1))
    assert result["equity"] is None
    assert result["unrealized_pnl"] is None
    assert result["pnl_available"] is False
    assert result["risk"]["halted"]
    assert result["positions"][0]["unrealized_pnl"] is None


def test_missing_history_does_not_invent_a_stop_or_profit(db, eligible):
    feed, _ = opened(db, eligible)
    feed.bars = (bar(NOW + timedelta(minutes=10)),)
    result = cycle_book(db, feed, NOW + timedelta(minutes=15))["account"]
    assert result["fills_count"] == 1
    assert result["equity"] is None
    assert result["risk"]["halted"]


def test_internal_history_gap_cannot_credit_a_later_target(db, eligible):
    feed, _ = opened(db, eligible)
    feed.bars += (
        bar(NOW + timedelta(minutes=5)),
        bar(NOW + timedelta(minutes=15), high="106", close="104"),
    )
    result = cycle_book(db, feed, NOW + timedelta(minutes=20))["account"]
    assert result["fills_count"] == 1
    assert result["equity"] is None
    assert result["risk"]["halted"]


def test_cash_reconciliation_blocks_entries_on_ledger_mismatch(db, eligible):
    feed = Feed()
    cycle_book(db, feed, NOW)
    account_row(db, NOW).cash -= D("1")
    feed.advance()
    snapshot = cycle_book(db, feed, NOW + timedelta(minutes=5))["account"]
    assert snapshot["fills"] == []
    assert snapshot["reconciliation_ok"] is False
    assert snapshot["pnl_available"] is False and snapshot["equity"] is None
    assert snapshot["risk"]["reason"] == "ledger_mismatch"


def test_expired_setup_not_replayed_after_restart(db, eligible):
    feed = Feed()
    cycle_book(db, feed, NOW)
    row = db.scalar(select(PaperAnalysisRow).where(PaperAnalysisRow.agent_code == "CRYPTO-01"))
    row.pending = {**row.pending, "expires_at": (NOW + timedelta(minutes=1)).isoformat()}
    feed.advance()
    assert cycle_book(db, feed, NOW + timedelta(minutes=5))["account"]["fills"] == []


def test_trade_history_is_append_only(db, eligible):
    opened(db, eligible)
    with pytest.raises(DBAPIError), db.begin_nested():
        db.execute(text("UPDATE private.paper_trades SET fee = 0"))


def test_read_only_snapshot_and_strict_control_api(database_url):
    app = create_app(Settings(database_url=database_url, paper_desks_enabled=True))
    with TestClient(app) as client:
        response = client.get("/api/v1/paper/operations")
        assert response.status_code == 200
        payload = response.json()
        assert payload["mode"] == "internal_paper" and payload["live_execution"] is False
        assert payload["worker"]["fresh"] is False
        assert payload["account"]["starting_cash"] == "10000"
        assert client.post("/api/v1/paper/control", json={"paused": "false"}).status_code == 422
        assert (
            client.post("/api/v1/paper/control", json={"paused": True, "buy": True}).status_code
            == 422
        )
        paused = client.post("/api/v1/paper/control", json={"paused": True})
        assert paused.status_code == 200 and paused.json()["paused"] is True
        assert client.post("/api/v1/paper/control", json={"paused": False}).status_code == 200
