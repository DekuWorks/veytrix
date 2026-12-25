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
