"""Daily AAPL and SPY bars from Alpaca's market-data host. Read only.

This module can reach one host, `data.alpaca.markets`, which serves prices and has
no order route. The trading hosts are not named anywhere outside alpaca-py. The
keys are sent as headers, so redirects are refused: following one would hand
the keys to another host.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from veytrix_market.paper_analysis import Bar, closed_candles, valid_bar

SOURCE_ID = "alpaca-iex-daily"
BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
SYMBOLS = ("AAPL", "SPY")
CACHE_TTL = timedelta(minutes=15)
FAILURE_TTL = timedelta(minutes=5)
LOOKBACK = timedelta(days=14)
MAX_BYTES = 1_000_000


class EquityDataUnavailable(Exception):
    """The bars could not be read. The message holds no key and no response body."""


@dataclass(frozen=True)
class Credentials:
    key: str
    secret: str

    def __repr__(self) -> str:
        return "Credentials(<redacted>)"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


_open = build_opener(_NoRedirect).open


def credentials_from_environment() -> Credentials | None:
    """Paper keys only. A live key is never read here."""

    key = os.environ.get("ALPACA_PAPER_API_KEY", "").strip()
    secret = os.environ.get("ALPACA_PAPER_SECRET_KEY", "").strip()
    return Credentials(key, secret) if key and secret else None


def _bar(row: object) -> tuple[datetime, Decimal]:
    if not isinstance(row, dict):
        raise EquityDataUnavailable("A bar was not an object.")
    stamp, close = row.get("t"), row.get("c")
    if not isinstance(stamp, str) or not isinstance(close, Decimal):
        raise EquityDataUnavailable("A bar was missing its time or close.")
    try:
        start = datetime.fromisoformat(stamp)
    except ValueError as exc:
        raise EquityDataUnavailable("A bar time was not a timestamp.") from exc
    if start.tzinfo is None or not close.is_finite() or close <= 0:
        raise EquityDataUnavailable("A bar failed validation.")
    return start.astimezone(UTC), close


def parse_bars(payload: object, symbol: str) -> tuple[tuple[datetime, Decimal], ...]:
    """Return `(bar_start, close)` pairs, oldest first."""

    bars = payload.get("bars") if isinstance(payload, dict) else None
    rows = bars.get(symbol) if isinstance(bars, dict) else None
    if not isinstance(rows, list) or not rows:
        raise EquityDataUnavailable("No bars were returned.")
    parsed = sorted(_bar(row) for row in rows)
    if len({start for start, _close in parsed}) != len(parsed):
        raise EquityDataUnavailable("A bar was duplicated.")
    return tuple(parsed)


def fetch_daily(
    symbol: str, credentials: Credentials, *, now: datetime, opener: Callable = _open
) -> tuple[tuple[datetime, Decimal], ...]:
    if symbol not in SYMBOLS:
        raise EquityDataUnavailable("That symbol is not on the desk list.")
    query = urlencode(
        {
            "symbols": symbol,
            "timeframe": "1Day",
            "start": (now - LOOKBACK).date().isoformat(),
            "adjustment": "all",
            "feed": "iex",
            "limit": 20,
        }
    )
    request = Request(
        f"{BARS_URL}?{query}",
        headers={
            "Accept": "application/json",
            "APCA-API-KEY-ID": credentials.key,
            "APCA-API-SECRET-KEY": credentials.secret,
        },
        method="GET",
    )
    try:
        with opener(request, timeout=10) as response:
            body = response.read(MAX_BYTES + 1)
    except HTTPError as exc:
        # The chained error can hold the request, so only the status is kept.
        raise EquityDataUnavailable(f"Market data answered {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise EquityDataUnavailable("Market data could not be reached.") from None
    if len(body) > MAX_BYTES:
        raise EquityDataUnavailable("The market data response was too large.")
    try:
        payload = json.loads(body.decode("utf-8"), parse_float=Decimal, parse_int=Decimal)
    except (UnicodeError, json.JSONDecodeError):
        raise EquityDataUnavailable("Market data was not JSON.") from None
    return parse_bars(payload, symbol)


class EquityBars:
    """Caches each symbol. A failure is cached too, so an outage is not hammered."""

    def __init__(
        self,
        credentials: Credentials,
        *,
        opener: Callable = _open,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._credentials = credentials
        self._opener = opener
        self._clock = clock
        self._bars: dict[str, tuple[datetime, tuple[tuple[datetime, Decimal], ...]]] = {}
        self._failed: dict[str, tuple[datetime, str]] = {}

    def __call__(self, symbol: str) -> tuple[tuple[datetime, Decimal], ...]:
        now = self._clock()
        held = self._bars.get(symbol)
        if held is not None and now - held[0] < CACHE_TTL:
            return held[1]
        failed = self._failed.get(symbol)
        if failed is not None and now - failed[0] < FAILURE_TTL:
            raise EquityDataUnavailable(failed[1])
        try:
            bars = fetch_daily(symbol, self._credentials, now=now, opener=self._opener)
        except EquityDataUnavailable as exc:
            self._failed[symbol] = (now, str(exc))
            raise
        self._failed.pop(symbol, None)
        self._bars[symbol] = (now, bars)
        return bars


# This adapter serves the new local paper ledger, separately from EquityBars and
# MAC-01. Crypto historical data is public; stock data uses only paper-key names.
# Both paths remain GET-only on the same market-data host. No trading client is
# imported here and neither public crypto requests nor errors carry credentials.
PAPER_CRYPTO_URL = "https://data.alpaca.markets/v1beta3/crypto/us/bars"
PAPER_CRYPTO_SYMBOLS = frozenset({"BTC/USD", "ETH/USD", "SOL/USD"})
PAPER_CRYPTO_TTL = timedelta(seconds=60)
PAPER_MAX_BARS = 120
PAPER_MAX_PAGES = 3
PAPER_CRYPTO_SOURCE = "alpaca-crypto-us"
PAPER_EQUITY_SOURCE = "alpaca-iex"


class PaperDataUnavailable(EquityDataUnavailable):
    """A bounded, credential-free reason that a paper observation is unavailable."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"Paper market data unavailable: {reason}.")


def source_id(symbol: str) -> str:
    if symbol in PAPER_CRYPTO_SYMBOLS:
        return PAPER_CRYPTO_SOURCE
    if symbol in SYMBOLS:
        return PAPER_EQUITY_SOURCE
    raise PaperDataUnavailable("unsupported_symbol")


def _paper_bar(row: object) -> Bar:
    if not isinstance(row, dict) or not isinstance(row.get("t"), str):
        raise PaperDataUnavailable("invalid_candle")
    try:
        start = datetime.fromisoformat(row["t"])
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("naive timestamp")
        bar = Bar(
            start=start.astimezone(UTC),
            open=row.get("o"),
            high=row.get("h"),
            low=row.get("l"),
            close=row.get("c"),
            volume=row.get("v"),
        )
    except (ValueError, OverflowError):
        raise PaperDataUnavailable("invalid_candle") from None
    if not valid_bar(bar):
        raise PaperDataUnavailable("invalid_candle")
    return bar


def _paper_page(body: bytes, symbol: str) -> tuple[list[Bar], str | None]:
    try:
        payload = json.loads(body.decode("utf-8"), parse_float=Decimal, parse_int=Decimal)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise PaperDataUnavailable("invalid_response") from None
    bars = payload.get("bars") if isinstance(payload, dict) else None
    rows = bars.get(symbol) if isinstance(bars, dict) else None
    if not isinstance(rows, list) or len(rows) > PAPER_MAX_BARS:
        raise PaperDataUnavailable("invalid_response")
    token = payload.get("next_page_token")
    if token is not None and (not isinstance(token, str) or len(token) > 2048 or not token):
        raise PaperDataUnavailable("invalid_pagination")
    return [_paper_bar(row) for row in rows], token


class PaperMarketFeed:
    """Closed OHLCV candles for the owner's experimental paper observations.

    Crypto is 5Min and deliberately sends no authentication headers, even when
    stock credentials exist. Equities are daily IEX, requiring a complete paper
    key pair. A missing entitlement or provider refusal remains an explicit
    unavailable result; the adapter does not substitute Coinbase or fake prices.
    Account-specific data terms still apply; no entitlement is declared by code.
    """

    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        opener: Callable = _open,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._credentials = credentials
        self._opener = opener
        self._clock = clock
        self._bars: dict[tuple[str, str], tuple[datetime, tuple[Bar, ...]]] = {}
        self._failed: dict[tuple[str, str], tuple[datetime, str]] = {}

    @staticmethod
    def source_id(symbol: str) -> str:
        return source_id(symbol)

    def __call__(self, symbol: str, timeframe: str) -> tuple[Bar, ...]:
        source_id(symbol)
        crypto = symbol in PAPER_CRYPTO_SYMBOLS
        if timeframe != ("5Min" if crypto else "1Day"):
            raise PaperDataUnavailable("unsupported_timeframe")
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise PaperDataUnavailable("invalid_clock")
        now = now.astimezone(UTC)
        cache_key = (symbol, timeframe)
        ttl = PAPER_CRYPTO_TTL if crypto else CACHE_TTL
        cached = self._bars.get(cache_key)
        if cached is not None and timedelta(0) <= now - cached[0] < ttl:
            return cached[1]
        failed = self._failed.get(cache_key)
        if failed is not None and timedelta(0) <= now - failed[0] < FAILURE_TTL:
            raise PaperDataUnavailable(failed[1])
        try:
            bars = self._fetch(symbol, timeframe, now=now, crypto=crypto)
        except PaperDataUnavailable as exc:
            self._failed[cache_key] = (now, exc.reason)
            raise
        self._failed.pop(cache_key, None)
        self._bars[cache_key] = (now, bars)
        return bars

    def _fetch(
        self, symbol: str, timeframe: str, *, now: datetime, crypto: bool
    ) -> tuple[Bar, ...]:
        headers = {"Accept": "application/json", "User-Agent": "Veytrix personal paper research"}
        if not crypto:
            keys = self._credentials
            if keys is None or not keys.key.strip() or not keys.secret.strip():
                raise PaperDataUnavailable("missing_alpaca_paper_keys")
            if keys.key.startswith("AK"):
                raise PaperDataUnavailable("paper_credentials_required")
            headers.update({"APCA-API-KEY-ID": keys.key, "APCA-API-SECRET-KEY": keys.secret})
        query = {
            "symbols": symbol,
            "timeframe": timeframe,
            "start": (now - timedelta(days=2 if crypto else 180)).isoformat(),
            "end": now.isoformat(),
            "limit": str(PAPER_MAX_BARS),
            "sort": "desc",
        }
        if not crypto:
            query.update(feed="iex", adjustment="all")
        base = PAPER_CRYPTO_URL if crypto else BARS_URL
        combined: list[Bar] = []
        tokens: set[str] = set()
        for _page in range(PAPER_MAX_PAGES):
            request = Request(f"{base}?{urlencode(query)}", headers=headers, method="GET")
            try:
                with self._opener(request, timeout=10) as response:
                    body = response.read(MAX_BYTES + 1)
            except HTTPError as exc:
                raise PaperDataUnavailable(f"alpaca_http_{exc.code}") from None
            except (URLError, TimeoutError, OSError):
                raise PaperDataUnavailable("alpaca_unreachable") from None
            if len(body) > MAX_BYTES:
                raise PaperDataUnavailable("response_too_large")
            rows, token = _paper_page(body, symbol)
            combined.extend(rows)
            try:
                closed = closed_candles(combined, now=now, timeframe=timeframe)
            except (ValueError, OverflowError):
                raise PaperDataUnavailable("invalid_candles") from None
            if len(closed) >= 52 or token is None:
                if not closed:
                    raise PaperDataUnavailable("no_closed_candles")
                return closed[-PAPER_MAX_BARS:]
            if token in tokens:
                raise PaperDataUnavailable("invalid_pagination")
            tokens.add(token)
            query["page_token"] = token
        if not closed:
            raise PaperDataUnavailable("no_closed_candles")
        # A bounded partial result is honest: analysis reports insufficient bars.
        return closed[-PAPER_MAX_BARS:]
