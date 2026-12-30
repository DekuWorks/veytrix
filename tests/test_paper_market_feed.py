"""Paper market-data boundary. Every response is a fixture; no network calls."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from veytrix_market.equity_bars import (
    CACHE_TTL,
    FAILURE_TTL,
    MAX_BYTES,
    PAPER_CRYPTO_TTL,
    Credentials,
    PaperDataUnavailable,
    PaperMarketFeed,
    source_id,
)

NOW = datetime(2026, 12, 30, 17, tzinfo=UTC)
KEYS = Credentials("PK-test-only", "paper-secret-test-only")


def row(start: datetime, **changes) -> dict:
    return {"t": start.isoformat(), "o": 100, "h": 105, "l": 99, "c": 101.25, "v": 20, **changes}


def payload(symbol="BTC/USD", rows=None, token=None) -> bytes:
    if rows is None:
        rows = [row(NOW - timedelta(minutes=5 * i)) for i in range(52, 0, -1)]
    return json.dumps({"bars": {symbol: rows}, "next_page_token": token}).encode()


class Opener:
    def __init__(self, *answers: bytes | Exception) -> None:
        self.answers = list(answers)
        self.requests: list = []

    def __call__(self, request, timeout):
        assert timeout == 10
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


@pytest.mark.parametrize("symbol", ["BTC/USD", "ETH/USD", "SOL/USD"])
def test_crypto_is_public_get_only_and_never_sends_stock_credentials(symbol) -> None:
    opener = Opener(payload(symbol))
    bars = PaperMarketFeed(KEYS, opener=opener, clock=lambda: NOW)(symbol, "5Min")

    assert len(bars) == 52 and bars[-1].close == Decimal("101.25")
    assert bars[-1].start == NOW - timedelta(minutes=5)
    request = opener.requests[0]
    parts = urlsplit(request.full_url)
    query = parse_qs(parts.query)
    assert parts.scheme == "https" and parts.hostname == "data.alpaca.markets"
    assert parts.path == "/v1beta3/crypto/us/bars"
    assert request.get_method() == "GET" and request.data is None
    assert not any("key" in name.lower() for name, _value in request.header_items())
    assert KEYS.key not in request.full_url and KEYS.secret not in request.full_url
    assert query["symbols"] == [symbol] and query["timeframe"] == ["5Min"]
    assert query["sort"] == ["desc"] and query["limit"] == ["120"]
    assert source_id(symbol) == "alpaca-crypto-us"


def test_equities_are_keyed_daily_iex_and_current_day_is_excluded() -> None:
    rows = [row(NOW.replace(hour=5) - timedelta(days=i)) for i in range(52, -1, -1)]
    opener = Opener(payload("AAPL", rows))
    bars = PaperMarketFeed(KEYS, opener=opener, clock=lambda: NOW)("AAPL", "1Day")
    assert len(bars) == 52
    assert bars[-1].start.date() < NOW.date()
    request = opener.requests[0]
    query = parse_qs(urlsplit(request.full_url).query)
    assert request.host == "data.alpaca.markets"
    assert query["feed"] == ["iex"] and query["timeframe"] == ["1Day"]
    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers["apca-api-key-id"] == KEYS.key
    assert headers["apca-api-secret-key"] == KEYS.secret
    assert PaperMarketFeed.source_id("SPY") == "alpaca-iex"


@pytest.mark.parametrize(
    ("symbol", "frame", "keys", "reason"),
    [
        ("AAPL", "1Day", None, "missing_alpaca_paper_keys"),
        ("SPY", "1Day", Credentials("", "test"), "missing_alpaca_paper_keys"),
        ("SPY", "1Day", Credentials("AK-test", "test"), "paper_credentials_required"),
        ("TSLA", "1Day", KEYS, "unsupported_symbol"),
        ("BTC/USD", "1Day", None, "unsupported_timeframe"),
        ("AAPL", "5Min", KEYS, "unsupported_timeframe"),
    ],
)
def test_unsupported_or_unconfigured_reads_do_not_open_a_socket(
    symbol, frame, keys, reason
) -> None:
    opener = Opener()
    with pytest.raises(PaperDataUnavailable) as caught:
        PaperMarketFeed(keys, opener=opener, clock=lambda: NOW)(symbol, frame)
    assert caught.value.reason == reason and opener.requests == []


def test_crypto_and_equity_success_caches_use_separate_intervals() -> None:
    clock = {"now": NOW}
    stock_rows = [row(NOW.replace(hour=5) - timedelta(days=i)) for i in range(52, 0, -1)]
    opener = Opener(payload(), payload("AAPL", stock_rows), payload(), payload("AAPL", stock_rows))
    feed = PaperMarketFeed(KEYS, opener=opener, clock=lambda: clock["now"])
    feed("BTC/USD", "5Min")
    feed("AAPL", "1Day")
    clock["now"] += PAPER_CRYPTO_TTL - timedelta(seconds=1)
    feed("BTC/USD", "5Min")
    feed("AAPL", "1Day")
    assert len(opener.requests) == 2
    clock["now"] += timedelta(seconds=1)
    feed("BTC/USD", "5Min")
    feed("AAPL", "1Day")
    assert len(opener.requests) == 3
    clock["now"] = NOW + CACHE_TTL
    feed("AAPL", "1Day")
    assert len(opener.requests) == 4


def test_failure_backoff_does_not_serve_expired_success() -> None:
    clock = {"now": NOW}
    opener = Opener(payload(), URLError("private provider detail"), payload())
    feed = PaperMarketFeed(opener=opener, clock=lambda: clock["now"])
    feed("BTC/USD", "5Min")
    clock["now"] += PAPER_CRYPTO_TTL
    for _ in range(3):
        with pytest.raises(PaperDataUnavailable, match="alpaca_unreachable"):
            feed("BTC/USD", "5Min")
    assert len(opener.requests) == 2
    clock["now"] += FAILURE_TTL
    assert feed("BTC/USD", "5Min")
    assert len(opener.requests) == 3


def test_in_progress_candles_are_filtered_and_older_pages_fill_context() -> None:
    first = [row(NOW - timedelta(minutes=5 * i)) for i in range(20, -1, -1)]
    second = [row(NOW - timedelta(minutes=5 * i)) for i in range(52, 20, -1)]
    opener = Opener(payload(rows=first, token="next-page"), payload(rows=second))
    bars = PaperMarketFeed(opener=opener, clock=lambda: NOW)("BTC/USD", "5Min")
    assert len(bars) == 52 and bars[-1].start == NOW - timedelta(minutes=5)
    assert parse_qs(urlsplit(opener.requests[1].full_url).query)["page_token"] == ["next-page"]


def test_pagination_has_a_strict_three_request_bound() -> None:
    answers = [
        payload(rows=[row(NOW - timedelta(minutes=5 * (i + 1)))], token=f"page-{i}")
        for i in range(3)
    ]
    opener = Opener(*answers)
    bars = PaperMarketFeed(opener=opener, clock=lambda: NOW)("BTC/USD", "5Min")
    assert len(bars) == 3 and len(opener.requests) == 3


@pytest.mark.parametrize(
    "answer",
    [
        b"not json",
        b"[]",
        b'{"bars":null}',
        payload("WRONG"),
        b" " * (MAX_BYTES + 1),
        payload(rows=[]),
        payload(rows=[row(NOW)]),
        payload(rows=[row(NOW - timedelta(minutes=5))] * 2),
        payload(rows=[row(NOW - timedelta(minutes=5), c=True)]),
        payload(rows=[row(NOW - timedelta(minutes=5), c="101")]),
        payload(rows=[row(NOW - timedelta(minutes=5), c=float("nan"))]),
        payload(rows=[row(NOW - timedelta(minutes=5), c=0)]),
        payload(rows=[row(NOW - timedelta(minutes=5), h=100)]),
        payload(rows=[row(NOW - timedelta(minutes=5), v=-1)]),
        payload(rows=[row(NOW.replace(tzinfo=None) - timedelta(minutes=5))]),
        payload(rows=[row(NOW - timedelta(minutes=5))] * 121),
        payload(token="x" * 2049),
        TimeoutError(),
        URLError("paper-secret-test-only"),
        HTTPError(
            "https://data.alpaca.markets", 403, "private", {}, io.BytesIO(KEYS.secret.encode())
        ),
        HTTPError(
            "https://data.alpaca.markets",
            302,
            "private",
            {"Location": "https://evil.example"},
            None,
        ),
    ],
)
def test_bad_reads_are_unavailable_without_credentials_or_response_body(answer) -> None:
    with pytest.raises(PaperDataUnavailable) as caught:
        PaperMarketFeed(KEYS, opener=Opener(answer), clock=lambda: NOW)("BTC/USD", "5Min")
    assert KEYS.key not in str(caught.value) and KEYS.secret not in str(caught.value)
    assert caught.value.__suppress_context__ or caught.value.reason in {
        "response_too_large",
        "no_closed_candles",
        "invalid_response",
        "invalid_candle",
        "invalid_pagination",
    }


def test_repeated_page_token_is_unavailable() -> None:
    opener = Opener(
        payload(rows=[row(NOW - timedelta(minutes=5))], token="same"),
        payload(rows=[row(NOW - timedelta(minutes=10))], token="same"),
    )
    with pytest.raises(PaperDataUnavailable, match="invalid_pagination"):
        PaperMarketFeed(opener=opener, clock=lambda: NOW)("BTC/USD", "5Min")
