"""Provider-window regressions must not replay already-consumed candles or signals."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from veytrix_api.models import PaperAnalysisRow, PaperBookPositionRow
from veytrix_api.paper_book import cycle_book
from veytrix_market.paper_analysis import Bar

D = Decimal
NOW = datetime(2026, 12, 30, 12, tzinfo=UTC)
DAILY_CURSOR = datetime(2026, 12, 24, 5, tzinfo=UTC)


def candle(start, *, low="99", high="101", close="100"):
    return Bar(start, D("100"), D(high), D(low), D(close), D("10"))


class Feed:
    def __init__(self):
        self.bars = tuple(candle(NOW - timedelta(minutes=5 * i)) for i in range(53, 0, -1))

    def __call__(self, symbol, _timeframe):
        if symbol != "BTC/USD":
            raise ValueError("fixture source unavailable")
        return self.bars


class DailyFeed:
    def __init__(self):
        dates = []
        current = DAILY_CURSOR - timedelta(days=1)
        while len(dates) < 52:
            if current.weekday() < 5:
                dates.append(current)
            current -= timedelta(days=1)
        self.bars = tuple(candle(start) for start in reversed(dates))

    def __call__(self, symbol, _timeframe):
        if symbol != "AAPL":
            raise ValueError("fixture source unavailable")
        return self.bars


@pytest.fixture(scope="module")
def engine():
    result = create_engine(scratch_database("veytrix_paper_cursor_test"))
    yield result
    result.dispose()


@pytest.fixture()
def db(engine, monkeypatch):
    def eligible(bars, **_kwargs):
        return {
            "status": "eligible",
            "summary": "Synthetic cursor-regression fixture.",
            "entry": "100",
            "stop": "98",
            "target": "105",
            "as_of": bars[-1].start.isoformat(),
        }

    monkeypatch.setattr("veytrix_api.paper_book.analyze", eligible)
    with Session(engine) as session:
        yield session
        session.rollback()


def opened(db):
    feed = Feed()
    assert cycle_book(db, feed, NOW)["account"]["fills_count"] == 0
    # Both protective levels were crossed before the entry at this candle's close.
    # They must never be applied retroactively to the newly opened position.
    feed.bars += (candle(NOW, low="97", high="106"),)
    snapshot = cycle_book(db, feed, NOW + timedelta(minutes=5))["account"]
    assert snapshot["fills_count"] == 1
    position = db.scalar(select(PaperBookPositionRow))
    assert position is not None and position.last_bar_at == NOW
    return feed, position


def daily_opened(db):
    feed = DailyFeed()
    assert cycle_book(db, feed, DAILY_CURSOR + timedelta(hours=7))["account"]["fills_count"] == 0
    feed.bars += (candle(DAILY_CURSOR, low="97", high="106"),)
    snapshot = cycle_book(db, feed, DAILY_CURSOR + timedelta(days=1, hours=7))["account"]
    assert snapshot["fills_count"] == 1
    position = db.scalar(select(PaperBookPositionRow))
    assert position is not None and position.symbol == "AAPL"
    assert position.last_bar_at == DAILY_CURSOR
    return feed, position


def test_older_fresh_window_invalidates_valuation_without_rolling_back_cursor(db):
    feed, position = opened(db)
    previous_price = position.mark_price
    feed.bars = feed.bars[:-1]
    snapshot = cycle_book(db, feed, NOW + timedelta(minutes=6))["account"]

    assert position.last_bar_at == NOW
    assert position.mark_price == previous_price
    assert position.mark_at is None
    assert snapshot["fills_count"] == 1
    assert snapshot["equity"] is None and snapshot["unrealized_pnl"] is None
    assert snapshot["pnl_available"] is False
    assert snapshot["risk"]["halted"] is True


def test_recovery_does_not_exit_on_entry_candle_and_later_protection_still_runs(db):
    feed, position = opened(db)
    complete_window = feed.bars
    feed.bars = complete_window[:-1]
    cycle_book(db, feed, NOW + timedelta(minutes=6))

    feed.bars = complete_window
    recovered = cycle_book(db, feed, NOW + timedelta(minutes=7))["account"]
    assert recovered["fills_count"] == 1
    assert position.closed_at is None
    assert position.last_bar_at == position.mark_at == NOW
    assert recovered["pnl_available"] is True

    later = NOW + timedelta(minutes=5)
    feed.bars += (candle(later, low="97", high="102", close="101"),)
    protected = cycle_book(db, feed, NOW + timedelta(minutes=10))["account"]
    sales = [fill for fill in protected["fills"] if fill["side"] == "sell"]
    assert len(sales) == 1
    assert sales[0]["bar_at"] == later.isoformat()
    assert sales[0]["reason"] == "stop_loss"
    assert position.closed_at is not None
    assert protected["reconciliation_ok"] is True


def test_older_window_cannot_recreate_an_older_analysis_or_pending_signal(db):
    feed, _position = opened(db)
    analysis = db.scalar(select(PaperAnalysisRow).where(PaperAnalysisRow.agent_code == "CRYPTO-01"))
    assert analysis is not None and analysis.pending is not None
    previous_data_at = analysis.data_at
    previous_signal_at = datetime.fromisoformat(analysis.pending["signal_at"])
    previous_signal_id = analysis.pending["signal_id"]

    feed.bars = feed.bars[:-1]
    cycle_book(db, feed, NOW + timedelta(minutes=6))

    assert analysis.data_at == previous_data_at
    # Discarding a pending setup is safe. Keeping it must preserve its monotonic identity.
    if analysis.pending is not None:
        assert datetime.fromisoformat(analysis.pending["signal_at"]) >= previous_signal_at
        assert analysis.pending["signal_id"] == previous_signal_id


@pytest.mark.parametrize("missing", ["before_window", "inside_window"])
def test_daily_history_without_stored_cursor_blocks_exits_and_valuation(db, missing):
    feed, position = daily_opened(db)
    previous_price = position.mark_price
    if missing == "before_window":
        # A resumed worker sees 52 valid later sessions, but none covers its old cursor.
        dates = []
        current = DAILY_CURSOR + timedelta(days=4)
        while len(dates) < 52:
            if current.weekday() < 5:
                dates.append(current)
            current += timedelta(days=1)
        feed.bars = tuple(candle(start, high="106", close="104") for start in dates)
    else:
        # The window straddles the cursor but omits that processed candle entirely.
        feed.bars = tuple(bar for bar in feed.bars if bar.start != DAILY_CURSOR)
        feed.bars += (candle(DAILY_CURSOR + timedelta(days=4), high="106", close="104"),)
    now = feed.bars[-1].start + timedelta(days=1, hours=7)
    snapshot = cycle_book(db, feed, now)["account"]

    assert snapshot["fills_count"] == 1
    assert position.closed_at is None
    assert position.last_bar_at == DAILY_CURSOR
    assert position.mark_price == previous_price and position.mark_at is None
    assert snapshot["equity"] is None and snapshot["unrealized_pnl"] is None
    assert snapshot["pnl_available"] is False and snapshot["risk"]["halted"] is True


@pytest.mark.parametrize(
    ("low", "high", "close", "reason"),
    [("97", "102", "101", "stop_loss"), ("99", "106", "104", "take_profit")],
)
def test_daily_covered_history_allows_later_protection_across_holiday_weekend(
    db, low, high, close, reason
):
    feed, position = daily_opened(db)
    # Thursday Dec 24 -> Monday Dec 28: Christmas Friday plus a normal weekend.
    later = DAILY_CURSOR + timedelta(days=4)
    assert DAILY_CURSOR.weekday() == 3 and later.weekday() == 0
    feed.bars += (candle(later, low=low, high=high, close=close),)
    snapshot = cycle_book(db, feed, later + timedelta(days=1, hours=7))["account"]

    sales = [fill for fill in snapshot["fills"] if fill["side"] == "sell"]
    assert len(sales) == 1
    assert sales[0]["bar_at"] == later.isoformat()
    assert sales[0]["reason"] == reason
    assert position.closed_at is not None
    assert snapshot["reconciliation_ok"] is True
    assert snapshot["pnl_available"] is True
