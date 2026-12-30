"""Experimental long-only SR-CANDLE-01 observations for a local paper ledger.

This is a deterministic research rule, not a validated trading edge. It uses
local candle values without external connections and is independent of MAC-01. A setup
uses 50 preceding candles, then a rejection candle, then a confirmation candle.
Entry is the confirmation close: a later simulator must account for its own
fill timing, fees and slippage, rather than claim this historical price was
available before the candle closed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

STRATEGY_ID = "SR-CANDLE-01"
REQUIRED_CLOSED_BARS = 52
LEVEL_LOOKBACK = 20
MIN_RISK_FRACTION = Decimal("0.002")
MAX_RISK_FRACTION = Decimal("0.03")
MAX_SUPPORT_DISTANCE_FRACTION = Decimal("0.02")
SUPPORT_TOLERANCE = Decimal("0.003")
STOP_BUFFER_FRACTION = Decimal("0.001")
TREND_TOLERANCE = Decimal("0.002")
MAX_CONSOLIDATION_RANGE = Decimal("0.08")
REWARD_RISK = Decimal("2")
NEW_YORK = ZoneInfo("America/New_York")


@dataclass(frozen=True, slots=True)
class Bar:
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


def _aware(value: datetime) -> bool:
    return (
        isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None
    )


def bar_end(start: datetime, timeframe: str) -> datetime:
    """Conservative completion; equity sessions never use today's partial bar.

    Daily aggregates are held until at least 24 hours after their timestamp and
    the next New York midnight. This deliberately does not guess exchange close,
    holidays or early closes, and is conservative across DST transitions.
    """

    if not _aware(start):
        raise ValueError("An aware candle timestamp is required.")
    start = start.astimezone(UTC)
    if timeframe == "5Min":
        return start + timedelta(minutes=5)
    if timeframe == "1Day":
        following_day = start.astimezone(NEW_YORK).date() + timedelta(days=1)
        midnight = datetime.combine(following_day, time.min, tzinfo=NEW_YORK).astimezone(UTC)
        return max(start + timedelta(days=1), midnight)
    raise ValueError("Only 5Min and 1Day candles are supported.")


def valid_bar(bar: Bar) -> bool:
    """Bound precision and magnitude before arithmetic or JSON serialization."""

    if not isinstance(bar, Bar) or not _aware(bar.start):
        return False
    values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
    if any(
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value.as_tuple().exponent < -18
        or value.copy_abs() > Decimal("1e18")
        for value in values
    ):
        return False
    return (
        min(bar.open, bar.high, bar.low, bar.close) > 0
        and bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
        and bar.volume >= 0
    )


def closed_candles(bars: Sequence[Bar], *, now: datetime, timeframe: str) -> tuple[Bar, ...]:
    """Ignore current/future bars; reject ambiguous or malformed closed history."""

    if not _aware(now) or timeframe not in {"5Min", "1Day"}:
        raise ValueError("An aware clock and supported timeframe are required.")
    if len(bars) > 2000:
        raise ValueError("The candle window is too large.")
    closed: list[Bar] = []
    for bar in bars:
        if not isinstance(bar, Bar) or not _aware(bar.start):
            raise ValueError("A candle timestamp was invalid.")
        if bar_end(bar.start, timeframe) > now:
            continue
        if not valid_bar(bar):
            raise ValueError("A closed candle failed validation.")
        if timeframe == "5Min" and (
            bar.start.second or bar.start.microsecond or bar.start.minute % 5
        ):
            raise ValueError("A candle is not aligned to its timeframe.")
        closed.append(bar)
    closed.sort(key=lambda bar: bar.start)
    if len({bar.start for bar in closed}) != len(closed):
        raise ValueError("A closed candle was duplicated.")
    return tuple(closed)


def _text(value: Decimal) -> str:
    return format(value, "f")


def analyze(bars: Sequence[Bar], *, now: datetime, timeframe: str) -> dict[str, object]:
    """Describe a completed setup; every returned value is JSON-safe.

    Support/resistance and SMA20/50 exclude both setup candles. A bullish lower
    wick near support needs a later bullish close above the rejection high.
    Downtrends, wide consolidations, remote entries, extreme risk distances and
    resistance before the 2R target reject the candidate. No future candle is
    used to decide or score this observation.
    """

    details: dict[str, object] = {
        "required_closed_bars": REQUIRED_CLOSED_BARS,
        "context_bars": 50,
        "level_lookback": LEVEL_LOOKBACK,
        "sma20": None,
        "sma50": None,
        "range_fraction": None,
        "rejection": False,
        "confirmation": False,
        "risk_fraction": None,
        "support_distance_fraction": None,
        "resistance_room_r": None,
        "min_risk_fraction": _text(MIN_RISK_FRACTION),
        "max_risk_fraction": _text(MAX_RISK_FRACTION),
        "max_support_distance_fraction": _text(MAX_SUPPORT_DISTANCE_FRACTION),
    }
    result: dict[str, object] = {
        "strategy_id": STRATEGY_ID,
        "experimental": True,
        "status": "unavailable",
        "reason": "invalid_candles",
        "summary": "A validated closed-candle window is unavailable.",
        "timeframe": timeframe,
        "as_of": None,
        "bar_end": None,
        "closed_bars": 0,
        "entry": None,
        "stop": None,
        "target": None,
        "support": None,
        "resistance": None,
        "trend": None,
        "risk_reward": None,
        "details": details,
    }

    def finish(status: str, reason: str, summary: str) -> dict[str, object]:
        result.update(status=status, reason=reason, summary=summary)
        return result

    try:
        closed = closed_candles(bars, now=now, timeframe=timeframe)
    except (ValueError, OverflowError):
        return result
    result["closed_bars"] = len(closed)
    if closed:
        result["as_of"] = closed[-1].start.astimezone(UTC).isoformat()
        result["bar_end"] = bar_end(closed[-1].start, timeframe).isoformat()
    if len(closed) < REQUIRED_CLOSED_BARS:
        return finish(
            "unavailable", "insufficient_closed_bars", "At least 52 closed candles are needed."
        )
    recent = closed[-REQUIRED_CLOSED_BARS:]
    maximum_age = timedelta(minutes=15) if timeframe == "5Min" else timedelta(days=5)
    if now - bar_end(recent[-1].start, timeframe) > maximum_age:
        return finish("unavailable", "stale_data", "The latest completed candle is too old.")
    if timeframe == "5Min" and any(
        after.start - before.start != timedelta(minutes=5)
        for before, after in zip(recent, recent[1:], strict=False)
    ):
        return finish("unavailable", "candle_gap", "The five-minute context has a missing candle.")
    context, rejection, confirmation = recent[:-2], recent[-2], recent[-1]
    support = min(bar.low for bar in context[-LEVEL_LOOKBACK:])
    resistance = max(bar.high for bar in context[-LEVEL_LOOKBACK:])
    sma20 = sum((bar.close for bar in context[-20:]), Decimal(0)) / Decimal(20)
    sma50 = sum((bar.close for bar in context), Decimal(0)) / Decimal(50)
    difference = (sma20 - sma50) / sma50
    trend = (
        "uptrend"
        if difference > TREND_TOLERANCE
        else "downtrend"
        if difference < -TREND_TOLERANCE
        else "consolidation"
    )
    range_fraction = (resistance - support) / support
    result.update(support=_text(support), resistance=_text(resistance), trend=trend)
    details.update(sma20=_text(sma20), sma50=_text(sma50), range_fraction=_text(range_fraction))
    body = abs(rejection.close - rejection.open)
    span = rejection.high - rejection.low
    lower_wick = min(rejection.open, rejection.close) - rejection.low
    rejected_support = (
        span > 0
        and rejection.volume > 0
        and abs(rejection.low - support) / support <= SUPPORT_TOLERANCE
        and rejection.close >= rejection.open
        and rejection.close > support
        and rejection.close >= rejection.low + span * Decimal("0.6")
        and lower_wick >= max(body * Decimal(2), span * Decimal("0.4"))
    )
    confirmed = (
        confirmation.volume > 0
        and confirmation.close > confirmation.open
        and confirmation.close > rejection.high
        and confirmation.low >= rejection.low
    )
    details.update(rejection=rejected_support, confirmation=confirmed)
    if not rejected_support or not confirmed:
        return finish(
            "watching",
            "waiting_for_confirmation",
            "Watching for a bullish support rejection followed by a completed confirmation candle.",
        )
    entry = confirmation.close
    stop = min(support, rejection.low, confirmation.low) - entry * STOP_BUFFER_FRACTION
    risk = entry - stop
    target = entry + REWARD_RISK * risk
    risk_fraction = risk / entry
    support_distance = (entry - support) / support
    room = (resistance - entry) / risk
    result.update(entry=_text(entry), stop=_text(stop), target=_text(target), risk_reward="2")
    details.update(
        risk_fraction=_text(risk_fraction),
        support_distance_fraction=_text(support_distance),
        resistance_room_r=_text(room),
    )
    if trend == "downtrend":
        return finish(
            "rejected", "counter_trend", "The bullish setup is against the context downtrend."
        )
    if trend == "consolidation" and range_fraction > MAX_CONSOLIDATION_RANGE:
        return finish(
            "rejected", "wide_consolidation", "The context range exceeds the consolidation limit."
        )
    if stop <= 0 or risk_fraction < MIN_RISK_FRACTION:
        return finish(
            "rejected", "risk_too_small", "The stop distance is too small for this research rule."
        )
    if risk_fraction > MAX_RISK_FRACTION:
        return finish(
            "rejected", "risk_too_large", "The stop distance exceeds the research risk limit."
        )
    if support_distance > MAX_SUPPORT_DISTANCE_FRACTION:
        return finish(
            "rejected", "entry_too_far_from_support", "Confirmation is too far above prior support."
        )
    if room < REWARD_RISK:
        return finish(
            "rejected", "insufficient_resistance_room", "Prior resistance is below the 2R target."
        )
    return finish(
        "eligible",
        "confirmed_support_rejection",
        "Completed bullish support rejection and confirmation have room for a 2R paper target.",
    )
