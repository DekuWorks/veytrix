"""Alpaca daily bars. No test here opens a socket."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.error import HTTPError, URLError

import pytest

from veytrix_market import equity_bars
from veytrix_market.equity_bars import (
    CACHE_TTL,
    FAILURE_TTL,
    Credentials,
    EquityBars,
    EquityDataUnavailable,
    credentials_from_environment,
    fetch_daily,
)

NOW = datetime(2026, 12, 23, 15, tzinfo=UTC)
KEYS = Credentials("test-key-id", "test-key-value")


def _payload(symbol: str = "AAPL", rows: list | None = None) -> bytes:
    bars = (
        [
            {"t": "2026-12-22T05:00:00Z", "o": 1, "h": 3, "l": 1, "c": 251.37, "v": 10},
            {"t": "2026-12-21T05:00:00Z", "o": 1, "h": 3, "l": 1, "c": 249.1, "v": 10},
        ]
        if rows is None
        else rows
    )
    return json.dumps({"bars": {symbol: bars}, "next_page_token": None}).encode()


class Opener:
    def __init__(self, *answers: bytes | Exception) -> None:
        self.answers = list(answers)
        self.requests: list = []

    def __call__(self, request, timeout):
        assert timeout <= 15
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


def test_bars_are_decimal_sorted_and_requested_read_only() -> None:
    opener = Opener(_payload())
    bars = fetch_daily("AAPL", KEYS, now=NOW, opener=opener)

    assert [close for _start, close in bars] == [Decimal("249.1"), Decimal("251.37")]
    assert bars[-1][0] == datetime(2026, 12, 22, 5, tzinfo=UTC)
    request = opener.requests[0]
    assert request.get_method() == "GET" and request.data is None
    assert request.host == "data.alpaca.markets"
    assert "feed=iex" in request.full_url and "timeframe=1Day" in request.full_url
    assert KEYS.key not in request.full_url and KEYS.secret not in request.full_url


@pytest.mark.parametrize(
    "answer",
    [
        URLError("down"),
        TimeoutError(),
        HTTPError("https://data.alpaca.markets", 403, "no", {}, io.BytesIO(b"test-key-value")),
        b"not json",
        b"[]",
        b'{"bars": null}',
        _payload(rows=[]),
        _payload("MSFT"),
        _payload(rows=[{"t": "2026-12-22T05:00:00Z", "c": 0}]),
        _payload(rows=[{"t": "2026-12-22T05:00:00Z", "c": -4}]),
        _payload(rows=[{"t": "2026-12-22T05:00:00", "c": 4}]),
        _payload(rows=[{"t": "yesterday", "c": 4}]),
        _payload(rows=[{"t": "2026-12-22T05:00:00Z", "c": "4"}]),
        _payload(rows=[{"t": "2026-12-22T05:00:00Z", "c": 4}] * 2),
    ],
)
def test_bad_answers_are_unavailable_and_never_show_a_key(answer: bytes | Exception) -> None:
    with pytest.raises(EquityDataUnavailable) as caught:
        fetch_daily("AAPL", KEYS, now=NOW, opener=Opener(answer))
    assert "test-key" not in str(caught.value) and "test-key" not in repr(KEYS)


def test_other_symbols_are_refused_before_any_request() -> None:
    opener = Opener()
    with pytest.raises(EquityDataUnavailable):
        fetch_daily("TSLA", KEYS, now=NOW, opener=opener)
    assert opener.requests == []


def test_success_and_failure_are_both_cached() -> None:
    clock = {"now": NOW}
    opener = Opener(_payload(), URLError("down"), _payload())
    bars = EquityBars(KEYS, opener=opener, clock=lambda: clock["now"])

    assert bars("AAPL") == bars("AAPL")
    assert len(opener.requests) == 1
    clock["now"] += CACHE_TTL
    for _ in range(3):
        with pytest.raises(EquityDataUnavailable):
            bars("AAPL")
    assert len(opener.requests) == 2
    clock["now"] += FAILURE_TTL
    assert bars("AAPL")
    assert len(opener.requests) == 3


def test_redirects_are_refused_so_keys_stay_on_one_host() -> None:
    handler = equity_bars._NoRedirect()

    assert handler.redirect_request(None, None, 302, "", {}, "https://evil.example") is None


def test_only_a_complete_paper_pair_enables_the_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALPACA_PAPER_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_PAPER_SECRET_KEY", raising=False)
    monkeypatch.setenv("ALPACA_LIVE_API_KEY", "live")
    monkeypatch.setenv("ALPACA_LIVE_SECRET_KEY", "live")
    assert credentials_from_environment() is None
    monkeypatch.setenv("ALPACA_PAPER_API_KEY", "paper")
    assert credentials_from_environment() is None
    monkeypatch.setenv("ALPACA_PAPER_SECRET_KEY", "paper")
    assert credentials_from_environment() == Credentials("paper", "paper")


def test_cache_window_is_shorter_than_a_day() -> None:
    assert CACHE_TTL < timedelta(days=1)
