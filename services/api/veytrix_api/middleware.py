"""Correlation ids and the process-local rate limit."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import time
import uuid
from collections.abc import Callable

from veytrix_api.logging_config import correlation_id_var
from veytrix_api.ratelimit import ProcessLocalRateLimiter

# The one route a probe may call freely. `auth.py` opens the same method and path.
HEALTH_ROUTE = ("GET", "/api/v1/health")
_CORRELATION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
logger = logging.getLogger("veytrix")


def correlation_id_from_headers(headers: list[tuple[bytes, bytes]]) -> str:
    for name, value in headers:
        if name.lower() == b"x-correlation-id":
            text = value.decode("latin-1", errors="ignore").strip()
            if _CORRELATION_ID.fullmatch(text):
                return text
            break
    return str(uuid.uuid4())


_PROXY_CACHE: dict[str, tuple[float, frozenset[str]]] = {}
_PROXY_CACHE_SECONDS = 10.0


def _normalise_address(value: str) -> str:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return value
    if isinstance(address, ipaddress.IPv6Address):
        # One IPv6 customer usually holds a whole /64.
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def _resolved_proxy_addresses(trusted_proxy: str) -> frozenset[str]:
    now = time.monotonic()
    cached = _PROXY_CACHE.get(trusted_proxy)
    if cached is not None and now - cached[0] < _PROXY_CACHE_SECONDS:
        return cached[1]
    addresses: set[str] = set()
    try:
        addresses.add(str(ipaddress.ip_address(trusted_proxy)))
    except ValueError:
        try:
            for item in socket.getaddrinfo(trusted_proxy, None):
                addresses.add(str(ipaddress.ip_address(item[4][0])))
        except (socket.gaierror, ValueError):
            addresses = set()
    resolved = frozenset(addresses)
    _PROXY_CACHE[trusted_proxy] = (now, resolved)
    return resolved


def _peer_is_trusted_proxy(peer: str, trusted_proxy: str) -> bool:
    if not trusted_proxy:
        return False
    if peer == trusted_proxy:
        return True
    try:
        peer_ip = str(ipaddress.ip_address(peer))
    except ValueError:
        return False
    return peer_ip in _resolved_proxy_addresses(trusted_proxy)


def _header_caller(scope: dict) -> str | None:
    values = [value for name, value in scope.get("headers", []) if name.lower() == b"x-real-ip"]
    if len(values) != 1:
        return None
    try:
        address = ipaddress.ip_address(values[0].decode("latin-1").strip())
    except ValueError:
        return None
    return _normalise_address(str(address))


def client_key(scope: dict, *, trusted_proxy: str = "") -> str:
    """Identify the caller for rate limits and login lockout.

    `X-Real-IP` is trusted only when the TCP peer is the known web proxy.
    A header on a direct API connection is ignored.
    """

    client = scope.get("client")
    peer = client[0] if client else "unknown"
    if _peer_is_trusted_proxy(peer, trusted_proxy.strip()):
        forwarded = _header_caller(scope)
        if forwarded is not None:
            return forwarded
    return _normalise_address(peer)


class CorrelationMiddleware:
    def __init__(self, app: Callable) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        correlation_id = correlation_id_from_headers(list(scope.get("headers", [])))
        token = correlation_id_var.set(correlation_id)
        status_code = 500
        started = time.perf_counter()

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                headers.append((b"x-correlation-id", correlation_id.encode("ascii")))
                headers.append((b"x-content-type-options", b"nosniff"))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            logger.info(
                "request",
                extra={
                    "http_method": scope.get("method"),
                    "path": scope.get("path"),
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                },
            )
            correlation_id_var.reset(token)


class RateLimitMiddleware:
    """Counts requests in this process. Only `GET /api/v1/health` is exempt, for probes."""

    def __init__(
        self,
        app: Callable,
        limiter: ProcessLocalRateLimiter,
        trusted_proxy: str = "",
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.trusted_proxy = trusted_proxy

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or (scope["method"], scope["path"]) == HEALTH_ROUTE:
            await self.app(scope, receive, send)
            return
        key = client_key(scope, trusted_proxy=self.trusted_proxy)
        allowed, remaining = self.limiter.check(key)
        limit_headers = [
            (b"x-ratelimit-limit", str(self.limiter.limit).encode("ascii")),
            (b"x-ratelimit-remaining", str(remaining).encode("ascii")),
        ]
        if not allowed:
            body = json.dumps(
                {
                    "detail": (
                        "Rate limit exceeded. This limit is process-local and is not "
                        "a distributed control."
                    )
                }
            ).encode("utf-8")
            headers = [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"retry-after", b"60"),
                *limit_headers,
            ]
            await send({"type": "http.response.start", "status": 429, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(limit_headers)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)
