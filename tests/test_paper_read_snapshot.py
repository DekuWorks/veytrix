"""A paper dashboard read cannot combine opposite sides of a worker commit."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from veytrix_api.main import create_app
from veytrix_api.models import PaperBookPositionRow, PaperTradeRow
from veytrix_api.paper_book import ACCOUNT_ID, STARTING_CASH, account_row
from veytrix_api.settings import Settings

D = Decimal
PRICE = D("100")
FEE = D("0.10")


def _commit_complete_buy(engine, now: datetime) -> uuid.UUID:
    """Commit cash, fees, a position and its fill together on another connection."""

    position_id = uuid.uuid4()
    with Session(engine) as writer:
        account = account_row(writer, now, lock=True)
        assert account.cash == STARTING_CASH
        writer.add(
            PaperBookPositionRow(
                id=position_id,
                account_id=ACCOUNT_ID,
                agent_code="CRYPTO-01",
                symbol="BTC/USD",
                timeframe="5Min",
                source_id="alpaca-crypto-us",
                quantity=D("1"),
                entry_price=PRICE,
                stop_price=D("98"),
                target_price=D("105"),
                entry_fee=FEE,
                mark_price=PRICE,
                mark_at=now - timedelta(minutes=5),
                last_bar_at=now - timedelta(minutes=5),
                opened_at=now,
                closed_at=None,
            )
        )
        writer.flush()
        account.cash -= PRICE + FEE
        account.fees += FEE
        account.updated_at = now
        writer.add(
            PaperTradeRow(
                id=uuid.uuid4(),
                account_id=ACCOUNT_ID,
                position_id=position_id,
                idempotency_key=f"snapshot-fixture:{position_id}",
                agent_code="CRYPTO-01",
                symbol="BTC/USD",
                side="buy",
                quantity=D("1"),
                price=PRICE,
                fee=FEE,
                realized_pnl=D("0"),
                reason="snapshot_regression_fixture",
                source_id="alpaca-crypto-us",
                bar_at=now - timedelta(minutes=5),
                created_at=now,
            )
        )
        writer.commit()
    return position_id


@pytest.mark.parametrize("commit_after", ["paper_accounts", "paper_book_positions"])
def test_operations_returns_one_snapshot_across_a_complete_worker_commit(commit_after: str) -> None:
    url = scratch_database("veytrix_paper_read_snapshot_test")
    writer_engine = create_engine(url)
    app = create_app(
        Settings(
            veytrix_env="local",
            database_url=url,
            veytrix_mode="paper",
            paper_desks_enabled=True,
        )
    )
    app.state.engine.dispose()
    # Make the unsafe default explicit: the endpoint must select its own snapshot
    # isolation before any read, rather than inheriting a stronger server default.
    reader_engine = create_engine(url, isolation_level="READ COMMITTED")
    app.state.engine = reader_engine
    now = datetime.now(UTC)
    with Session(writer_engine) as setup:
        account_row(setup, now)
        setup.commit()

    committed: list[uuid.UUID] = []

    def between_reader_queries(_connection, _cursor, statement, _parameters, _context, _many):
        query = statement.lower()
        if committed or not query.lstrip().startswith("select"):
            return
        if f"from private.{commit_after}" not in query:
            return
        # This SELECT has completed, but the reader's subsequent SELECT has not
        # started. The writer uses another engine and commits the entire fill.
        committed.append(_commit_complete_buy(writer_engine, now))

    event.listen(reader_engine, "after_cursor_execute", between_reader_queries)
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/paper/operations")
            assert response.status_code == 200, response.text
            assert len(committed) == 1, "The concurrent commit hook must actually run."
            before = response.json()
            assert before["account"]["reconciliation_ok"] is True
            assert before["account"]["risk"]["reason"] is None
            assert before["account"]["fills_count"] == 0
            assert D(before["account"]["cash"]) == STARTING_CASH
            assert D(before["account"]["fees"]) == 0
            assert D(before["account"]["equity"]) == STARTING_CASH
            assert before["positions"] == before["fills"] == []

            # A later HTTP request gets the complete committed state, proving
            # that the first response did not hide or roll back the worker fill.
            response = client.get("/api/v1/paper/operations")
            assert response.status_code == 200, response.text
            after = response.json()
            assert after["account"]["reconciliation_ok"] is True
            assert after["account"]["risk"]["reason"] is None
            assert after["account"]["fills_count"] == 1
            assert D(after["account"]["cash"]) == STARTING_CASH - PRICE - FEE
            assert D(after["account"]["fees"]) == FEE
            assert D(after["account"]["market_value"]) == PRICE
            assert D(after["account"]["equity"]) == STARTING_CASH - FEE
            assert len(after["positions"]) == len(after["fills"]) == 1
            assert after["positions"][0]["id"] == str(committed[0])
            assert D(after["fills"][0]["price"]) == PRICE
    finally:
        event.remove(reader_engine, "after_cursor_execute", between_reader_queries)
        reader_engine.dispose()
        writer_engine.dispose()
