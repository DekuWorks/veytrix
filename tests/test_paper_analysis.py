"""Synthetic candles exercise the experimental rule; these are not backtest results."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from veytrix_market.paper_analysis import Bar, analyze, bar_end

NOW = datetime(2026, 12, 30, 17, tzinfo=UTC)
D = Decimal


def setup() -> list[Bar]:
    context = [
        Bar(NOW - timedelta(minutes=5 * (52 - i)), D(101), D(105), D(100), D(101), D(20))
        for i in range(50)
    ]
    return [
        *context,
        Bar(NOW - timedelta(minutes=10), D("100.5"), D("100.7"), D(100), D("100.65"), D(20)),
        Bar(NOW - timedelta(minutes=5), D("100.65"), D("101.2"), D("100.6"), D(101), D(20)),
    ]


def test_completed_rejection_and_confirmation_are_eligible_and_json_safe() -> None:
    result = analyze(setup(), now=NOW, timeframe="5Min")

    assert result["status"] == "eligible"
    assert result["strategy_id"] == "SR-CANDLE-01" and result["experimental"] is True
    assert result["trend"] == "consolidation"
    assert result["support"] == "100" and result["resistance"] == "105"
    entry, stop, target = (D(result[name]) for name in ("entry", "stop", "target"))
    assert stop < entry < target <= D(result["resistance"])
    assert (target - entry) / (entry - stop) == D(2)
    assert result["risk_reward"] == "2"
    assert result["details"]["rejection"] is True
    assert result["details"]["confirmation"] is True
    assert result["bar_end"] == NOW.isoformat()
    json.dumps(result, allow_nan=False)


def test_bar_is_immutable() -> None:
    with pytest.raises(FrozenInstanceError):
        setup()[0].close = D(0)


def test_fifty_context_bars_are_required_before_the_two_setup_candles() -> None:
    result = analyze(setup()[1:], now=NOW, timeframe="5Min")
    assert result["status"] == "unavailable"
    assert result["reason"] == "insufficient_closed_bars"
    assert result["closed_bars"] == 51
    assert result["entry"] is None


def test_open_and_future_candles_cannot_change_the_signal_or_levels() -> None:
    bars = setup()
    expected = analyze(bars, now=NOW, timeframe="5Min")
    future = [
        Bar(NOW + timedelta(minutes=5 * i), D(200), D(1000), D(1), D(900), D(5000))
        for i in range(3)
    ]
    assert analyze([*bars, *future], now=NOW, timeframe="5Min") == expected
    before_close = analyze(bars, now=NOW - timedelta(microseconds=1), timeframe="5Min")
    assert before_close["reason"] == "insufficient_closed_bars"


def test_prior_levels_exclude_the_rejection_and_confirmation_candles() -> None:
    bars = setup()
    bars[-2] = replace(bars[-2], low=D("99.8"))
    bars[-1] = replace(bars[-1], high=D(106))
    result = analyze(bars, now=NOW, timeframe="5Min")
    assert result["status"] == "eligible"
    assert result["support"] == "100" and result["resistance"] == "105"
    assert D(result["stop"]) < D("99.8")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"close": D("NaN")}, "invalid_candles"),
        ({"close": D("Infinity")}, "invalid_candles"),
        ({"close": D("1e999999")}, "invalid_candles"),
        ({"close": D("1e-999999")}, "invalid_candles"),
        ({"close": D(0)}, "invalid_candles"),
        ({"volume": D(-1)}, "invalid_candles"),
        ({"high": D(100)}, "invalid_candles"),
        ({"start": NOW.replace(tzinfo=None)}, "invalid_candles"),
    ],
)
def test_bad_candles_are_unavailable(change: dict, reason: str) -> None:
    bars = setup()
    bars[0] = replace(bars[0], **change)
    result = analyze(bars, now=NOW, timeframe="5Min")
    assert result["status"] == "unavailable" and result["reason"] == reason


def test_duplicates_gaps_misalignment_and_stale_data_fail_closed() -> None:
    bars = setup()
    assert analyze([*bars, bars[0]], now=NOW, timeframe="5Min")["reason"] == "invalid_candles"
    gap = [replace(bars[0], start=bars[0].start - timedelta(minutes=10)), *bars[1:]]
    assert analyze(gap, now=NOW, timeframe="5Min")["reason"] == "candle_gap"
    misaligned = [replace(bars[0], start=bars[0].start + timedelta(seconds=1)), *bars[1:]]
    assert analyze(misaligned, now=NOW, timeframe="5Min")["reason"] == "invalid_candles"
    assert (
        analyze(bars, now=NOW + timedelta(minutes=16), timeframe="5Min")["reason"] == "stale_data"
    )


def test_an_unconfirmed_rejection_is_watching_not_a_fill_candidate() -> None:
    bars = setup()
    bars[-1] = replace(bars[-1], close=D("100.6"))
    result = analyze(bars, now=NOW, timeframe="5Min")
    assert result["status"] == "watching"
    assert result["details"]["rejection"] is True
    assert result["details"]["confirmation"] is False
    assert result["entry"] is None


@pytest.mark.parametrize(
    ("early_close", "trend", "status"),
    [("104", "downtrend", "rejected"), ("100.5", "uptrend", "eligible")],
)
def test_context_trend_uses_only_preceding_fifty_closes(early_close, trend, status) -> None:
    bars = setup()
    bars[:30] = [replace(bar, open=D(early_close), close=D(early_close)) for bar in bars[:30]]
    result = analyze(bars, now=NOW, timeframe="5Min")
    assert result["trend"] == trend and result["status"] == status
    if status == "rejected":
        assert result["reason"] == "counter_trend"


@pytest.mark.parametrize(
    ("entry", "reason"),
    [("104", "risk_too_large"), ("102.1", "entry_too_far_from_support")],
)
def test_risk_and_entry_distance_limits(entry: str, reason: str) -> None:
    bars = setup()
    bars[-1] = replace(bars[-1], close=D(entry), high=D(entry))
    result = analyze(bars, now=NOW, timeframe="5Min")
    assert result["status"] == "rejected" and result["reason"] == reason


def test_minimum_stop_distance_and_room_to_prior_resistance() -> None:
    bars = setup()
    bars[-2] = replace(bars[-2], open=D("100.005"), close=D("100.007"), high=D("100.008"))
    bars[-1] = replace(
        bars[-1], open=D("100.007"), close=D("100.01"), high=D("100.02"), low=D("100.006")
    )
    assert analyze(bars, now=NOW, timeframe="5Min")["reason"] == "risk_too_small"
    bars = setup()
    bars[:50] = [replace(bar, high=D(102)) for bar in bars[:50]]
    assert analyze(bars, now=NOW, timeframe="5Min")["reason"] == "insufficient_resistance_room"
    bars[:50] = [replace(bar, high=D(110)) for bar in bars[:50]]
    assert analyze(bars, now=NOW, timeframe="5Min")["reason"] == "wide_consolidation"


def test_zero_volume_cannot_confirm_a_setup() -> None:
    bars = setup()
    bars[-1] = replace(bars[-1], volume=D(0))
    assert analyze(bars, now=NOW, timeframe="5Min")["status"] == "watching"


def test_daily_bars_wait_for_completion_and_expire_conservatively() -> None:
    bars = [
        replace(bar, start=NOW.replace(hour=5) - timedelta(days=52 - i))
        for i, bar in enumerate(setup())
    ]
    assert analyze(bars, now=NOW, timeframe="1Day")["status"] == "eligible"
    assert analyze(bars, now=NOW + timedelta(days=6), timeframe="1Day")["reason"] == "stale_data"
    today = replace(bars[-1], start=NOW.replace(hour=5))
    assert analyze([*bars, today], now=NOW, timeframe="1Day") == analyze(
        bars, now=NOW, timeframe="1Day"
    )
    # A fall-back day has 25 hours; midnight, not a fixed 24h, is the conservative boundary.
    assert bar_end(datetime(2026, 11, 1, 4, tzinfo=UTC), "1Day") == datetime(
        2026, 11, 2, 5, tzinfo=UTC
    )


def test_wrong_timeframe_and_naive_clock_are_unavailable() -> None:
    assert analyze(setup(), now=NOW, timeframe="1Min")["status"] == "unavailable"
    assert (
        analyze(setup(), now=NOW.replace(tzinfo=None), timeframe="5Min")["status"] == "unavailable"
    )
