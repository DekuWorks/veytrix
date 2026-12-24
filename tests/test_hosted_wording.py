"""Text the API returns must be true in the mode that is running."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from hosted_helpers import ORIGIN, PASSWORD, WEB_PROXY, hosted_settings, login_values
from veytrix_api.auth import LOGIN_PATH
from veytrix_api.comms import discussion, facts
from veytrix_api.credentials import parse_totp_secret, totp_code
from veytrix_api.main import create_app
from veytrix_api.models import DeskRunRow
from veytrix_api.routers import market
from veytrix_api.settings import DEFAULT_DATABASE_URL, Settings
from veytrix_market.coinbase import DailyBar, LiveTicker, QuoteSeries

FALSE_WHEN_HOSTED = re.compile(
    r"this machine|loopback|local[- ]only|not authenticated|authentication is not configured"
    r"|local database|local display",
    re.IGNORECASE,
)
NOW = datetime(2026, 12, 23, 15, tzinfo=UTC)
BAR = DailyBar(NOW, Decimal(2), Decimal(3), Decimal(1), Decimal(2), Decimal(5))
TICKER = LiveTicker(
    price=Decimal(2),
    bid=Decimal(2),
    ask=Decimal(2),
    size=Decimal(1),
    volume=Decimal(1),
    trade_time="2026-12-23T15:00:00Z",
    trade_id=1,
    retrieved_at=NOW,
)
PRICE_PATHS = (
    "/api/v1/market/instruments",
    "/api/v1/market/instruments/BTC-USD/ticker",
    "/api/v1/market/instruments/BTC-USD/bars?interval=1d",
    "/api/v1/market/instruments/BTC-USD/bars?interval=1m",
    "/api/v1/market/health",
)


@pytest.fixture(scope="module")
def database_url() -> str:
    return scratch_database("veytrix_wording_test")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    series = QuoteSeries(bars=(BAR,), retrieved_at=NOW)
    monkeypatch.setattr(market, "get_ticker", lambda _symbol: TICKER)
    monkeypatch.setattr(market, "get_daily", lambda _symbol, _limit: series)
    monkeypatch.setattr(market, "get_minute", lambda _symbol, _limit: series)
    monkeypatch.setattr(market, "utc_now", lambda: NOW)


@pytest.fixture()
def hosted(database_url: str):
    app = create_app(hosted_settings(veytrix_mode="paper"))
    app.state.engine.dispose()
    app.state.engine = create_engine(database_url)
    with TestClient(app, base_url=ORIGIN, client=(WEB_PROXY, 50000)) as client:
        code = totp_code(parse_totp_secret(login_values()[1]), int(time.time()) // 30)
        signed_in = client.post(
            LOGIN_PATH,
            json={"password": PASSWORD, "code": code},
            headers={"Origin": ORIGIN, "X-Real-IP": "203.0.113.50"},
        )
        assert signed_in.status_code == 200, signed_in.text
        yield client
    app.state.engine.dispose()


def test_no_hosted_response_claims_to_be_local(hosted: TestClient) -> None:
    schema = hosted.get("/api/v1/openapi.json").json()
    paths = [
        path
        for path, methods in schema["paths"].items()
        if "get" in methods
        and "{" not in path
        and not any(
            item.get("required") and item["in"] == "query"
            for item in methods["get"].get("parameters", [])
        )
    ]
    assert len(paths) > 25
    wrong = {}
    for index, path in enumerate(["/api/v1/openapi.json", *paths, *PRICE_PATHS]):
        response = hosted.get(path, headers={"X-Real-IP": f"203.0.113.{index}"})
        assert response.status_code == 200, (path, response.text)
        found = FALSE_WHEN_HOSTED.findall(response.text)
        if found:
            wrong[path] = found
    assert wrong == {}

    posture = hosted.get("/api/v1/providers/posture", headers={"X-Real-IP": "198.51.100.1"})
    assert posture.json()["runtime_mode"] == "paper"

    for path in PRICE_PATHS:
        body = hosted.get(path, headers={"X-Real-IP": "198.51.100.2"}).json()
        text = body.get("disclaimer") or body["note"]
        assert "for the signed-in owner only" in text
        assert "No order is sent" in text
        if "/BTC-USD/" in path:
            assert "not redistributed, and not investment advice" in text


def test_local_prices_keep_their_wording() -> None:
    app = create_app(Settings(veytrix_env="local", database_url=DEFAULT_DATABASE_URL))
    with TestClient(app) as client:
        for path in PRICE_PATHS:
            body = client.get(path).json()
            assert "on this machine only" in (body.get("disclaimer") or body["note"])
    app.state.engine.dispose()


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        ("2026-12-23T01:00:00+00:00", False),  # Tuesday 8 PM in New York, Wednesday in UTC
        ("2026-12-23T04:59:59+00:00", False),  # one second before Wednesday starts
        ("2026-12-23T05:00:00+00:00", True),
        ("2026-12-24T01:00:00+00:00", True),  # Wednesday 8 PM in New York, Thursday in UTC
        ("2026-12-24T05:00:00+00:00", False),
        ("2027-07-07T04:00:00+00:00", True),  # midnight in summer time
        ("2027-07-08T03:59:59+00:00", True),
    ],
)
def test_boardroom_day_follows_new_york(moment: str, expected: bool) -> None:
    assert discussion.is_boardroom_day(datetime.fromisoformat(moment)) is expected


@pytest.mark.parametrize(
    ("moment", "scheduled"),
    [
        (datetime(2026, 12, 23, 1, tzinfo=UTC), False),
        (datetime(2026, 12, 24, 1, tzinfo=UTC), True),
    ],
)
def test_opening_line_matches_the_new_york_evening(
    database_url: str, monkeypatch: pytest.MonkeyPatch, moment: datetime, scheduled: bool
) -> None:
    monkeypatch.setattr(discussion, "_now", lambda: moment)
    app = create_app(Settings(veytrix_env="local", database_url=database_url))
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/comms/discussions",
            json={"topic": "Boardroom", "kind": "boardroom", "agenda": ["Risk limits"]},
        )
    app.state.engine.dispose()
    assert response.status_code == 200, response.text
    opening = next(
        item for item in response.json()["messages"] if "session opened" in item["content"]
    )
    assert opening["meta"]["scheduled"] is scheduled
    assert ("off schedule" in opening["content"]) is not scheduled


def test_etf_desk_reports_the_bar_it_read(database_url: str) -> None:
    engine = create_engine(database_url)
    with Session(engine) as db:
        assert "No fresh ETF data has been read." in facts.etf_facts(db)[0].text
        db.add(
            DeskRunRow(
                agent_code="ETF-01",
                state="active",
                heartbeat_at=NOW,
                data_at=datetime(2026, 12, 22, 5, tzinfo=UTC),
                source_id="alpaca-iex-daily",
                worker_id="test",
                updated_at=NOW,
            )
        )
        db.flush()
        assert "SPY daily bar read was for 2026-12-22" in facts.etf_facts(db)[0].text
        db.rollback()
    engine.dispose()
