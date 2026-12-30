"""Recurring, deterministic desk work over the independent paper book.

The caller owns the transaction. A transaction advisory lock, durable due times,
and unique event fingerprints prevent parallel workers or a restart from repeating
the same work. No role calls a model, broker, swap runner, or signing adapter.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select
from sqlalchemy.exc import InterfaceError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from veytrix_api.models import (
    AgentPresenceRow,
    AgentRow,
    DeskRunRow,
    PaperAnalysisRow,
    PaperDeskRow,
    PaperEventRow,
    PaperSwapFillRow,
    PaperSwapOrderRow,
    SourceEventRow,
)

if TYPE_CHECKING:
    from veytrix_market.equity_bars import PaperMarketFeed

logger = logging.getLogger("veytrix")
CYCLE_LOCK_KEY = 861_947_021
BOOK_INTERVAL_SECONDS = 60
SCAN_MAX_AGE_SECONDS = 120


@dataclass(frozen=True)
class Job:
    code: str
    kind: str
    interval: int


# Roads runs last so its report includes the results produced in this cycle.
JOBS = (
    Job("DAY-01", "crypto_intraday_analysis", 60),
    Job("STOCK-01", "equity_daily_analysis", 60),
    Job("CRYPTO-01", "crypto_market_analysis", 60),
    Job("ETF-01", "etf_daily_analysis", 60),
    Job("RESEARCH-01", "sec_metadata_review", 900),
    Job("DEFI-01", "paper_swap_ledger_review", 900),
    Job("FUTURES-01", "futures_source_readiness", 900),
    Job("RISK-01", "paper_risk_review", 60),
    Job("TREASURY-01", "paper_ledger_reconciliation", 60),
    Job("SUPERVISOR-01", "paper_operations_review", 60),
)
CODES = frozenset(job.code for job in JOBS)
MARKET_SYMBOLS = {
    "DAY-01": ("BTC/USD",),
    "STOCK-01": ("AAPL",),
    "CRYPTO-01": ("BTC/USD", "ETH/USD", "SOL/USD"),
    "ETF-01": ("SPY",),
}


@dataclass(frozen=True)
class Result:
    state: str
    source: str
    data_at: datetime | None
    reason: str | None
    summary: str
    details: dict


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _stamp(value: datetime | None) -> str | None:
    return _aware(value).isoformat() if value is not None else None


def _parse_stamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return _aware(datetime.fromisoformat(value))
    except ValueError:
        return None


def _source_status(result: dict) -> dict:
    statuses = result.get("source_status", {})
    if not isinstance(statuses, dict):
        return {}
    return {
        str(source)[:64]: {
            "state": status.get("state"),
            "reason": status.get("reason"),
            "data_at": status.get("data_at"),
        }
        for source, status in statuses.items()
        if isinstance(status, dict)
    }


def _event(
    db: Session,
    *,
    code: str,
    kind: str,
    now: datetime,
    fingerprint: str,
    summary: str,
    details: dict,
) -> PaperEventRow:
    existing = db.scalar(select(PaperEventRow).where(PaperEventRow.fingerprint == fingerprint))
    if existing is not None:
        return existing
    event = PaperEventRow(
        id=uuid.uuid4(),
        agent_code=code,
        event_type=kind,
        occurred_at=now,
        summary=summary[:1000],
        details=details,
        fingerprint=fingerprint,
    )
    db.add(event)
    db.flush()
    return event


def _market(db: Session, code: str, now: datetime, book_event: PaperEventRow) -> Result:
    rows = list(
        db.scalars(
            select(PaperAnalysisRow)
            .where(PaperAnalysisRow.agent_code == code)
            .order_by(PaperAnalysisRow.symbol)
        )
    )
    by_symbol = {row.symbol: row for row in rows}
    expected = MARKET_SYMBOLS[code]
    book_failed = book_event.details.get("failed") is True
    scan_age = (now - _aware(book_event.occurred_at)).total_seconds()
    scan_fresh = 0 <= scan_age <= SCAN_MAX_AGE_SECONDS
    sources_seen = book_event.details.get("source_status", {})
    available = []
    evidence = []
    for symbol in expected:
        row = by_symbol.get(symbol)
        if row is None:
            evidence.append({"symbol": symbol, "status": "unavailable", "reason": "no_analysis"})
            continue
        observation = sources_seen.get(symbol, {})
        fresh = (
            scan_fresh
            and observation.get("state") == "current"
            and _parse_stamp(observation.get("data_at"))
            == (_aware(row.data_at) if row.data_at is not None else None)
        )
        valid = (
            fresh
            and row.data_at is not None
            and row.status in {"watching", "eligible", "rejected"}
            and not book_failed
        )
        if valid:
            available.append(row)
        evidence.append(
            {
                "id": str(row.id),
                "symbol": row.symbol,
                "timeframe": row.timeframe,
                "status": row.status,
                "source_id": row.source_id,
                "data_at": _stamp(row.data_at),
                "evaluated_at": _stamp(row.created_at),
                "last_scan_at": _stamp(book_event.occurred_at),
                "fresh_evaluation": fresh,
                "summary": row.summary[:500],
            }
        )
    sources = {row.source_id for row in rows}
    source = next(iter(sources)) if len(sources) == 1 else "paper-market-data"
    dates = [_aware(row.data_at) for row in available if row.data_at is not None]
    details = {"analyses": evidence, "expected_symbols": list(expected), "model_called": False}
    if book_failed:
        return Result(
            "failed",
            source,
            None,
            "paper_book_cycle_failed",
            "The paper evaluation failed; previous market analyses were not treated as current.",
            details,
        )
    if len(available) != len(expected):
        reason = "partial_market_data" if available else "market_analysis_unavailable"
        missing = ", ".join(
            symbol for symbol in expected if symbol not in {r.symbol for r in available}
        )
        return Result(
            "blocked",
            source,
            min(dates) if dates else None,
            reason,
            f"Reviewed {len(available)} of {len(expected)} current analyses; "
            f"unavailable: {missing}.",
            details,
        )
    eligible = sum(row.status == "eligible" for row in available)
    label = "Crypto intraday" if code == "DAY-01" else "Market"
    summary = (
        f"{label} review: {len(available)} completed-bar analyses, {eligible} eligible setups. "
        + " ".join(f"{row.symbol}: {row.summary}" for row in available)
    )
    return Result("idle", source, min(dates), None, summary[:1000], details)


def _research(db: Session) -> Result:
    condition = SourceEventRow.source.startswith("https://www.sec.gov/Archives/edgar/data/")
    count = int(db.scalar(select(func.count()).select_from(SourceEventRow).where(condition)) or 0)
    rows = list(
        db.scalars(
            select(SourceEventRow)
            .where(condition)
            .order_by(SourceEventRow.first_public_at.desc(), SourceEventRow.id.desc())
            .limit(5)
        )
    )
    details = {
        "metadata_records": count,
        "filing_text_read": False,
        "recent": [
            {
                "id": str(row.id),
                "title": row.title,
                "url": row.source,
                "first_public_at": _stamp(row.first_public_at),
                "recorded_at": _stamp(row.recorded_at),
            }
            for row in rows
        ],
    }
    if not rows:
        return Result(
            "blocked",
            "sec-edgar",
            None,
            "no_sec_metadata",
            "Checked stored SEC filing metadata: none is available. No filing text was read.",
            details,
        )
    return Result(
        "idle",
        "sec-edgar",
        _aware(rows[0].first_public_at),
        None,
        f"Reviewed {count} stored SEC filing metadata records. Latest: {rows[0].title}. "
        "This review covers filing metadata and links, not filing text.",
        details,
    )


def _defi(db: Session) -> Result:
    orders = int(db.scalar(select(func.count()).select_from(PaperSwapOrderRow)) or 0)
    fills = int(db.scalar(select(func.count()).select_from(PaperSwapFillRow)) or 0)
    latest = db.scalar(select(func.max(PaperSwapFillRow.created_at)))
    return Result(
        "blocked",
        "paper-swap-ledger",
        _aware(latest) if latest else None,
        "no_defi_pool_provider" if orders == fills else "paper_swap_record_mismatch",
        f"Reviewed {orders} standalone simulated swap records and {fills} fill records. "
        "No hosted DeFi pool feed is connected; this job submits no swaps.",
        {
            "orders": orders,
            "fills": fills,
            "record_counts_match": orders == fills,
            "pool_feed_connected": False,
            "swap_submitted": False,
        },
    )


def _futures() -> Result:
    return Result(
        "blocked",
        "none",
        None,
        "no_futures_or_forex_provider",
        "Checked futures and forex readiness: no provider is configured. "
        "MES/MNQ are research labels; no futures or forex price or simulated fill was invented.",
        {
            "research_contracts": ["MES", "MNQ"],
            "market_feed_connected": False,
            "forex_feed_connected": False,
            "broker_connected": False,
        },
    )


def _risk(account: dict, now: datetime) -> Result:
    risk = account.get("risk") or {}
    reconciled = account.get("reconciliation_ok") is True
    paused = account.get("paused") is True
    halted = risk.get("halted") is True
    positions = account.get("positions") or []
    marks_fresh = account.get("marks_fresh") is True
    reason = (
        "paper_ledger_unreconciled"
        if not reconciled
        else "paper_account_paused"
        if paused
        else str(risk.get("reason") or "paper_risk_halted")
        if halted
        else "stale_position_marks"
        if positions and not marks_fresh
        else None
    )
    state = "failed" if not reconciled else "paused" if paused else "blocked" if reason else "idle"
    return Result(
        state,
        "internal-paper-ledger",
        _parse_stamp(account.get("updated_at")) or now,
        reason,
        f"Checked paper policy, account reconciliation and {len(positions)} open positions. "
        + (
            f"New simulated entries are blocked: {reason}."
            if reason
            else "No account risk halt is active."
        ),
        {
            "risk": risk,
            "policy": account.get("policy"),
            "reconciliation_ok": reconciled,
            "marks_fresh": marks_fresh,
            "account_paused": paused,
            "broker_execution": False,
        },
    )


def _treasury(account: dict, now: datetime) -> Result:
    reconciled = account.get("reconciliation_ok") is True
    pnl_available = account.get("pnl_available") is True
    positions = account.get("positions") or []
    fills = account.get("fills") or []
    reason = (
        "paper_ledger_unreconciled"
        if not reconciled
        else str(account.get("pnl_unavailable_reason") or "paper_valuation_unavailable")
        if not pnl_available
        else None
    )
    details = {
        "cash": account.get("cash"),
        "fees": account.get("fees"),
        "open_positions": len(positions),
        "reviewed_fill_records": len(fills),
        "reconciliation_ok": reconciled,
        "pnl_available": pnl_available,
        "pnl_unavailable_reason": account.get("pnl_unavailable_reason"),
        "realized_pnl": account.get("realized_pnl") if pnl_available else None,
        "unrealized_pnl": account.get("unrealized_pnl") if pnl_available else None,
        "equity": account.get("equity") if pnl_available else None,
        "transfer_submitted": False,
    }
    return Result(
        "failed" if not reconciled else "blocked" if reason else "idle",
        "internal-paper-ledger",
        _parse_stamp(account.get("updated_at")) or now,
        reason,
        f"Paper ledger {'reconciles' if reconciled else 'does not reconcile'}: "
        f"{len(positions)} open positions and {len(fills)} recent fill records reviewed. "
        + (
            f"Valuation unavailable: {reason}."
            if reason
            else "Cash, costs and paper valuations checked."
        ),
        details,
    )


def _supervisor(db: Session, now: datetime, book_status: dict) -> Result:
    rows = list(db.scalars(select(PaperDeskRow).where(PaperDeskRow.agent_code.in_(CODES))))
    others = [row for row in rows if row.agent_code != "SUPERVISOR-01"]
    counts = Counter(row.state for row in others)
    return Result(
        "idle",
        "paper-operations",
        now,
        None,
        f"Reviewed {len(others)} desk schedules: {counts['idle']} waiting for their next run, "
        f"{counts['blocked']} blocked, {counts['failed']} failed, {counts['paused']} paused. "
        "Heartbeat and completed analysis are distinct from a simulated fill.",
        {
            "desk_states": dict(counts),
            "source_status": book_status,
            "desks": [
                {
                    "agent_code": row.agent_code,
                    "state": row.state,
                    "last_success_at": _stamp(row.last_success_at),
                    "next_run_at": _stamp(row.next_run_at),
                    "block_reason": row.block_reason,
                }
                for row in others
            ],
        },
    )


def _result(
    db: Session, job: Job, now: datetime, account: dict, book_event: PaperEventRow
) -> Result:
    if job.code in MARKET_SYMBOLS:
        return _market(db, job.code, now, book_event)
    if job.code == "RESEARCH-01":
        return _research(db)
    if job.code == "DEFI-01":
        return _defi(db)
    if job.code == "FUTURES-01":
        return _futures()
    if job.code in {"RISK-01", "TREASURY-01"} and book_event.details.get("failed") is True:
        return Result(
            "failed",
            "internal-paper-ledger",
            _parse_stamp(account.get("updated_at")),
            "paper_book_cycle_failed",
            "Paper account review is blocked because the latest book evaluation failed.",
            {"account_evaluation_failed": True},
        )
    if job.code == "RISK-01":
        return _risk(account, now)
    if job.code == "TREASURY-01":
        return _treasury(account, now)
    return _supervisor(db, now, book_event.details.get("source_status", {}))


def _sync_legacy(db: Session, row: PaperDeskRow, worker_id: str, now: datetime) -> None:
    old = db.get(DeskRunRow, row.agent_code)
    if old is None:
        old = DeskRunRow(agent_code=row.agent_code)
        db.add(old)
    old.state = (
        "active"
        if row.state == "idle" and row.last_success_at is not None
        else "failed"
        if row.state == "failed"
        else "blocked"
        if row.state in {"blocked", "paused"}
        else "idle"
    )
    old.heartbeat_at = now
    old.data_at = row.data_at
    old.source_id = row.source_id
    old.block_reason = row.block_reason[:80] if row.block_reason else None
    old.paper_fill_id = None
    old.worker_id = worker_id
    old.updated_at = now
    presence = db.get(AgentPresenceRow, row.agent_code)
    if presence is None:
        presence = AgentPresenceRow(agent_code=row.agent_code, state="idle", conversation_id=None)
        db.add(presence)
    presence.lifecycle = (
        "working"
        if row.state == "running"
        else "blocked"
        if row.state in {"blocked", "paused"}
        else "failed"
        if row.state == "failed"
        else "idle"
    )
    presence.heartbeat_at = now
    presence.worker_id = worker_id
    presence.task_id = None
    presence.updated_at = now


def cycle(
    db: Session, feeds: PaperMarketFeed | None, *, worker_id: str, now: datetime | None = None
) -> list[str]:
    """Run due jobs and refresh presence. Commit atomically in the calling worker."""

    from veytrix_api.paper_book import account_snapshot, cycle_book

    current = _aware(now or datetime.now(UTC))
    if not db.scalar(select(func.pg_try_advisory_xact_lock(CYCLE_LOCK_KEY))):
        return []
    registry = {row.code: row for row in db.scalars(select(AgentRow))}
    rows = {
        row.agent_code: row
        for row in db.scalars(
            select(PaperDeskRow).where(PaperDeskRow.agent_code.in_(CODES)).with_for_update()
        )
    }
    for job in JOBS:
        if job.code not in rows:
            row = PaperDeskRow(
                agent_code=job.code,
                job_kind=job.kind,
                state="idle",
                heartbeat_at=current,
                last_success_at=None,
                next_run_at=current,
                interval_seconds=job.interval,
                source_id="none",
                data_at=None,
                block_reason=None,
                latest_result_id=None,
                latest_summary="First scheduled paper review is due.",
            )
            rows[job.code] = row
            db.add(row)
    db.flush()
    book_event = db.scalar(
        select(PaperEventRow)
        .where(PaperEventRow.event_type == "book_cycle")
        .order_by(PaperEventRow.occurred_at.desc())
        .limit(1)
    )
    book_due = (
        book_event is None
        or (current - _aware(book_event.occurred_at)).total_seconds() >= BOOK_INTERVAL_SECONDS
    )
    if book_due:
        try:
            with db.begin_nested():
                book = cycle_book(db, feeds, current)
                db.flush()
            details = {
                "failed": False,
                "analysis_count": len(book.get("analyses", [])),
                "source_status": _source_status(book),
                "broker_execution": False,
            }
            summary = (
                f"Evaluated the independent paper book and {details['analysis_count']} analyses."
            )
        except (OperationalError, InterfaceError, ProgrammingError):
            raise
        except Exception as exc:
            logger.error("paper book evaluation failed", extra={"error_class": type(exc).__name__})
            details = {
                "failed": True,
                "error_class": type(exc).__name__,
                "source_status": {},
                "broker_execution": False,
            }
            summary = "Paper book evaluation failed; partial simulation changes were rolled back."
        book_event = _event(
            db,
            code="SUPERVISOR-01",
            kind="book_cycle",
            now=current,
            fingerprint=f"paper-book:{current.isoformat()}",
            summary=summary,
            details=details,
        )
    assert book_event is not None
    account = account_snapshot(db, current)
    done: list[str] = []
    for job in JOBS:
        row = rows[job.code]
        row.heartbeat_at = current
        row.job_kind = job.kind
        row.interval_seconds = job.interval
        registered = registry.get(job.code)
        if registered is None or registered.status != "enabled":
            status = registered.status if registered is not None else "missing"
            row.state = "paused" if status == "paused" else "blocked"
            row.block_reason = f"registry_{status}"
            row.latest_summary = (
                f"Scheduled {job.kind.replace('_', ' ')} is stopped: registry {status}."
            )
            _sync_legacy(db, row, worker_id, current)
            continue
        if row.block_reason in {"registry_paused", "registry_disabled", "registry_missing"}:
            row.next_run_at = current
        if _aware(row.next_run_at) <= current:
            due = _aware(row.next_run_at)
            row.state = "running"
            try:
                result = _result(db, job, current, account, book_event)
            except (OperationalError, InterfaceError, ProgrammingError):
                raise
            except Exception as exc:
                logger.error(
                    "paper desk review failed",
                    extra={"agent_code": job.code, "error_class": type(exc).__name__},
                )
                result = Result(
                    "failed",
                    row.source_id,
                    row.data_at,
                    "paper_job_failed",
                    "The scheduled paper review failed; no result was invented.",
                    {"error_class": type(exc).__name__},
                )
            event = _event(
                db,
                code=job.code,
                kind=job.kind,
                now=current,
                fingerprint=f"paper-job:{job.code}:{due.isoformat()}",
                summary=result.summary,
                details={
                    "state": result.state,
                    "source_id": result.source,
                    "data_at": _stamp(result.data_at),
                    "block_reason": result.reason,
                    "model_called": False,
                    **result.details,
                },
            )
            row.state = result.state
            row.source_id = result.source
            row.data_at = result.data_at
            row.block_reason = result.reason[:120] if result.reason else None
            row.latest_result_id = event.id
            row.latest_summary = result.summary[:1000]
            if result.state == "idle":
                row.last_success_at = current
            row.next_run_at = current + timedelta(seconds=job.interval)
            done.append(job.code)
        _sync_legacy(db, row, worker_id, current)
        db.flush()
    # These legacy placeholders never represented registered desks or actual jobs.
    db.execute(
        delete(DeskRunRow).where(DeskRunRow.agent_code.in_(("YIELD", "NFT", "TAX-LIEN", "LAND")))
    )
    db.flush()
    return done
