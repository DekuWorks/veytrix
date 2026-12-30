"""Authenticated observations and pause control for an independent paper simulator."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from veytrix_api.db import get_db
from veytrix_api.models import PaperAnalysisRow, PaperDeskRow, PaperEventRow
from veytrix_api.paper_book import (
    account_row,
    account_snapshot,
    analysis_snapshot,
    event,
    stamp,
    utc,
)

router = APIRouter(prefix="/paper", tags=["paper operations"])


@router.get("/operations")
def operations(request: Request, db: Session = Depends(get_db)) -> dict:
    if db.get_bind().dialect.name == "postgresql":
        # One committed worker cycle must appear atomically: mixing old cash
        # with newer positions/fills would falsely signal a ledger mismatch.
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    now = datetime.now(UTC)
    desks = list(db.scalars(select(PaperDeskRow).order_by(PaperDeskRow.agent_code)))
    heartbeat = max((utc(r.heartbeat_at) for r in desks), default=None)
    enabled = request.app.state.settings.paper_desks_enabled
    account = account_snapshot(db, now)
    positions, fills = account.pop("positions"), account.pop("fills")
    events = list(
        db.scalars(
            select(PaperEventRow)
            .where(PaperEventRow.event_type != "book_cycle")
            .order_by(PaperEventRow.occurred_at.desc(), PaperEventRow.id)
            .limit(100)
        )
    )
    return {
        "mode": "internal_paper",
        "enabled": enabled,
        "live_execution": False,
        "order_submitted": False,
        "generated_at": stamp(now),
        "worker": {
            "heartbeat_at": stamp(heartbeat),
            "fresh": bool(
                enabled and heartbeat and timedelta(0) <= now - heartbeat <= timedelta(seconds=120)
            ),
        },
        "account": account,
        "positions": positions,
        "fills": fills,
        "analyses": [
            analysis_snapshot(r)
            for r in db.scalars(
                select(PaperAnalysisRow).order_by(
                    PaperAnalysisRow.agent_code, PaperAnalysisRow.symbol
                )
            )
        ],
        "desks": [
            {
                "agent_code": r.agent_code,
                "job_kind": r.job_kind,
                "state": r.state,
                "heartbeat_at": stamp(r.heartbeat_at),
                "last_success_at": stamp(r.last_success_at),
                "next_run_at": stamp(r.next_run_at),
                "interval_seconds": r.interval_seconds,
                "source_id": r.source_id,
                "data_at": stamp(r.data_at),
                "block_reason": r.block_reason,
                "latest_result_id": str(r.latest_result_id) if r.latest_result_id else None,
                "latest_summary": r.latest_summary,
            }
            for r in desks
        ],
        "events": [
            {
                "id": str(r.id),
                "agent_code": r.agent_code,
                "event_type": r.event_type,
                "occurred_at": stamp(r.occurred_at),
                "summary": r.summary,
                "details": r.details,
            }
            for r in events
        ],
    }


class PaperControl(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    paused: bool


@router.post("/control")
def control(body: PaperControl, db: Session = Depends(get_db)) -> dict:
    now = datetime.now(UTC)
    account = account_row(db, now, lock=True)
    if account.paused != body.paused:
        account.paused = body.paused
        account.updated_at = now
        event(
            db,
            "SUPERVISOR-01",
            "owner_control",
            "Internal entries and all MAC-01 submissions paused; "
            "only internal-book protective exits continue."
            if body.paused
            else "Owner pause released; each paper system retains its readiness and risk checks.",
            now,
            f"control:{now.isoformat()}",
            {"paused": body.paused},
        )
    db.commit()
    return {"mode": "internal_paper", "paused": account.paused, "live_execution": False}
