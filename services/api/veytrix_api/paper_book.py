"""Deterministic, cash-only forward simulation. No broker or language-model imports.

An eligible setup is observed first, then may fill at a later completed candle's
close, including declared costs. Stops apply only to candles after that entry.
This is a deliberately explicit bar-based approximation, not an exchange fill.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from veytrix_api.models import (
    AgentRow,
    PaperAccountRow,
    PaperAnalysisRow,
    PaperBookPositionRow,
    PaperEventRow,
    PaperTradeRow,
)
from veytrix_market.paper_analysis import Bar, analyze

D = Decimal
ZERO = D(0)
ACCOUNT_ID = "paper-v1"
STARTING_CASH = D("10000")
MONEY_STEP = D("0.00000001")
POLICY = {
    "risk_fraction": "0.005",
    "max_position_fraction": "0.10",
    "max_gross_fraction": "0.30",
    "daily_loss_fraction": "0.01",
    "weekly_loss_fraction": "0.03",
    "fee_bps": "10",
    "slippage_bps": "5",
}
FEE = D(POLICY["fee_bps"]) / 10000
SLIPPAGE = D(POLICY["slippage_bps"]) / 10000
UNIVERSE = (
    ("CRYPTO-01", "BTC/USD", "5Min"),
    ("CRYPTO-01", "ETH/USD", "5Min"),
    ("CRYPTO-01", "SOL/USD", "5Min"),
    ("DAY-01", "BTC/USD", "5Min"),
    ("STOCK-01", "AAPL", "1Day"),
    ("ETF-01", "SPY", "1Day"),
)
FILL_METHOD = "later_completed_bar_close_plus_costs"


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def stamp(value: datetime | None) -> str | None:
    return utc(value).isoformat() if value is not None else None


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_STEP, rounding=ROUND_HALF_UP)


def text_amount(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


def source_for(symbol: str) -> str:
    return "alpaca-crypto-us" if "/" in symbol else "alpaca-iex"


def fresh(data_at: datetime | None, now: datetime, timeframe: str) -> bool:
    if data_at is None:
        return False
    age = utc(now) - utc(data_at)
    # Daily marks are labelled as such, never described as live intraday quotes.
    maximum = timedelta(minutes=15) if timeframe == "5Min" else timedelta(days=5)
    return timedelta(0) <= age <= maximum


def account_row(db: Session, now: datetime, *, lock: bool = False) -> PaperAccountRow:
    query = select(PaperAccountRow).where(PaperAccountRow.id == ACCOUNT_ID)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is not None:
        return row
    day = utc(now).date()
    values = dict(
        id=ACCOUNT_ID,
        mode="internal_paper",
        starting_cash=STARTING_CASH,
        cash=STARTING_CASH,
        realized_pnl=ZERO,
        fees=ZERO,
        paused=False,
        day_key=day,
        week_key=day - timedelta(days=day.weekday()),
        day_equity=STARTING_CASH,
        week_equity=STARTING_CASH,
        day_halted=False,
        week_halted=False,
        updated_at=now,
    )
    # Initialization is safe when the first worker and a control request race.
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    db.execute(insert(PaperAccountRow).values(**values).on_conflict_do_nothing())
    row = db.scalar(query.with_for_update() if lock else query)
    assert row is not None
    return row


def event(
    db: Session,
    code: str,
    kind: str,
    summary: str,
    now: datetime,
    fingerprint: str,
    details: dict | None = None,
) -> None:
    if db.scalar(select(PaperEventRow.id).where(PaperEventRow.fingerprint == fingerprint)):
        return
    db.add(
        PaperEventRow(
            id=uuid.uuid4(),
            agent_code=code,
            event_type=kind,
            occurred_at=now,
            summary=summary[:1000],
            fingerprint=fingerprint,
            details=details or {},
        )
    )


def _positions(db: Session) -> list[PaperBookPositionRow]:
    return list(
        db.scalars(
            select(PaperBookPositionRow)
            .where(
                PaperBookPositionRow.account_id == ACCOUNT_ID,
                PaperBookPositionRow.closed_at.is_(None),
            )
            .order_by(PaperBookPositionRow.opened_at)
        )
    )


def _drawdown(equity: Decimal | None, baseline: Decimal) -> Decimal | None:
    if equity is None or baseline <= 0:
        return None
    return max(ZERO, (baseline - equity) / baseline)


def account_snapshot(db: Session, now: datetime) -> dict[str, Any]:
    """Read the independent book. Missing/stale marks are never valued at zero."""
    account = db.get(PaperAccountRow, ACCOUNT_ID)
    if account is None:
        # GET remains read-only; initialization belongs to the worker/control path.
        day = utc(now).date()
        account = PaperAccountRow(
            id=ACCOUNT_ID,
            mode="internal_paper",
            starting_cash=STARTING_CASH,
            cash=STARTING_CASH,
            realized_pnl=ZERO,
            fees=ZERO,
            paused=False,
            day_key=day,
            week_key=day - timedelta(days=day.weekday()),
            day_equity=STARTING_CASH,
            week_equity=STARTING_CASH,
            day_halted=False,
            week_halted=False,
            updated_at=now,
        )
    positions = _positions(db)
    marks_fresh = all(fresh(p.mark_at, now, p.timeframe) and p.mark_price for p in positions)
    market_value = (
        sum((money(p.quantity * p.mark_price) for p in positions), ZERO) if marks_fresh else None
    )
    unrealized = (
        sum(
            (
                money(p.quantity * p.mark_price) - money(p.quantity * p.entry_price) - p.entry_fee
                for p in positions
            ),
            ZERO,
        )
        if marks_fresh
        else None
    )
    equity = account.cash + market_value if market_value is not None else None
    # All fills, not the 100-row UI page, define the accounting reconciliation.
    trades = list(
        db.scalars(
            select(PaperTradeRow)
            .where(PaperTradeRow.account_id == ACCOUNT_ID)
            .order_by(PaperTradeRow.created_at.desc(), PaperTradeRow.id)
        )
    )
    cash_delta = sum(
        (
            (money(t.price * t.quantity) if t.side == "sell" else -money(t.price * t.quantity))
            - t.fee
            for t in trades
        ),
        ZERO,
    )
    expected_realized = sum((t.realized_pnl for t in trades), ZERO)
    expected_fees = sum((t.fee for t in trades), ZERO)
    tolerance = D("0.000001")
    reconciliation_ok = (
        abs(account.cash - account.starting_cash - cash_delta) <= tolerance
        and abs(account.realized_pnl - expected_realized) <= tolerance
        and abs(account.fees - expected_fees) <= tolerance
        and account.cash >= 0
    )
    if not reconciliation_ok:
        equity, unrealized = None, None
    daily = _drawdown(equity, account.day_equity)
    weekly = _drawdown(equity, account.week_equity)
    halted = (
        account.paused
        or account.day_halted
        or account.week_halted
        or not marks_fresh
        or not reconciliation_ok
    )
    reason = (
        "owner_paused"
        if account.paused
        else "ledger_mismatch"
        if not reconciliation_ok
        else "marks_unavailable_or_stale"
        if not marks_fresh
        else "weekly_loss_limit"
        if account.week_halted
        else "daily_loss_limit"
        if account.day_halted
        else None
    )
    return {
        "starting_cash": text_amount(account.starting_cash),
        "cash": text_amount(account.cash),
        "realized_pnl": text_amount(account.realized_pnl),
        "fees": text_amount(account.fees),
        "market_value": text_amount(market_value),
        "unrealized_pnl": text_amount(unrealized),
        "equity": text_amount(equity),
        "marks_fresh": bool(marks_fresh),
        "pnl_available": bool(marks_fresh and reconciliation_ok),
        "pnl_unavailable_reason": "The cash, fee or realized ledger does not reconcile."
        if not reconciliation_ok
        else None
        if marks_fresh
        else "One or more position marks are stale or unavailable.",
        "paused": account.paused,
        "updated_at": stamp(account.updated_at),
        "policy": POLICY,
        "reconciliation_ok": reconciliation_ok,
        "fill_method": FILL_METHOD,
        "fills_count": len(trades),
        "risk": {
            "halted": bool(halted),
            "reason": reason,
            "exposure": text_amount(market_value / equity)
            if equity and market_value is not None
            else None,
            "daily_drawdown": text_amount(daily),
            "weekly_drawdown": text_amount(weekly),
        },
        "positions": [
            {
                "id": str(p.id),
                "agent_code": p.agent_code,
                "symbol": p.symbol,
                "timeframe": p.timeframe,
                "quantity": text_amount(p.quantity),
                "entry_price": text_amount(p.entry_price),
                "stop_price": text_amount(p.stop_price),
                "target_price": text_amount(p.target_price),
                "entry_fee": text_amount(p.entry_fee),
                "mark_price": text_amount(p.mark_price),
                "mark_at": stamp(p.mark_at),
                "opened_at": stamp(p.opened_at),
                "source_id": p.source_id,
                "unrealized_pnl": text_amount(
                    money(p.quantity * p.mark_price)
                    - money(p.quantity * p.entry_price)
                    - p.entry_fee
                )
                if p.mark_price and fresh(p.mark_at, now, p.timeframe)
                else None,
            }
            for p in positions
        ],
        "fills": [
            {
                "id": str(t.id),
                "agent_code": t.agent_code,
                "symbol": t.symbol,
                "side": t.side,
                "quantity": text_amount(t.quantity),
                "price": text_amount(t.price),
                "fee": text_amount(t.fee),
                "realized_pnl": text_amount(t.realized_pnl),
                "reason": t.reason,
                "source_id": t.source_id,
                "bar_at": stamp(t.bar_at),
                "created_at": stamp(t.created_at),
            }
            for t in trades[:100]
        ],
    }


def _limits(db: Session, account: PaperAccountRow, now: datetime) -> dict:
    snapshot = account_snapshot(db, now)
    equity = D(snapshot["equity"]) if snapshot["equity"] is not None else None
    day = utc(now).date()
    week = day - timedelta(days=day.weekday())
    if equity is not None:
        if account.day_key != day:
            account.day_key, account.day_equity, account.day_halted = day, equity, False
        if account.week_key != week:
            account.week_key, account.week_equity, account.week_halted = week, equity, False
        if _drawdown(equity, account.day_equity) >= D(POLICY["daily_loss_fraction"]):
            account.day_halted = True
        if _drawdown(equity, account.week_equity) >= D(POLICY["weekly_loss_fraction"]):
            account.week_halted = True
    db.flush()
    return account_snapshot(db, now)


def _close(
    db: Session,
    account: PaperAccountRow,
    position: PaperBookPositionRow,
    raw_price: Decimal,
    bar: Bar,
    reason: str,
    now: datetime,
) -> None:
    price = money(raw_price * (1 - SLIPPAGE))
    fee = money(price * position.quantity * FEE)
    proceeds = money(price * position.quantity)
    entry_cost = money(position.entry_price * position.quantity)
    realized = proceeds - entry_cost - position.entry_fee - fee
    account.cash = money(account.cash + proceeds - fee)
    account.realized_pnl = money(account.realized_pnl + realized)
    account.fees = money(account.fees + fee)
    account.updated_at = now
    position.closed_at = now
    db.add(
        PaperTradeRow(
            id=uuid.uuid4(),
            account_id=ACCOUNT_ID,
            position_id=position.id,
            idempotency_key=f"close:{position.id}",
            agent_code=position.agent_code,
            symbol=position.symbol,
            side="sell",
            quantity=position.quantity,
            price=price,
            fee=fee,
            realized_pnl=realized,
            reason=reason,
            source_id=position.source_id,
            bar_at=bar.start,
            created_at=now,
        )
    )
    event(
        db,
        position.agent_code,
        "position_closed",
        f"{position.symbol} simulated position closed: {reason.replace('_', ' ')}.",
        now,
        f"close:{position.id}",
        {"position_id": str(position.id), "realized_pnl": text_amount(realized)},
    )
    db.flush()


def _mark_and_exit(
    db: Session,
    account: PaperAccountRow,
    symbol: str,
    bars: tuple[Bar, ...],
    timeframe: str,
    now: datetime,
) -> None:
    if not bars or not fresh(bars[-1].start, now, timeframe):
        return
    for position in [p for p in _positions(db) if p.symbol == symbol]:
        if utc(bars[-1].start) < utc(position.last_bar_at):
            # A delayed/cache-regressed response must never move the processing
            # cursor backward and make a previous (or entry) candle unseen again.
            position.mark_at = None
            event(
                db,
                "RISK-01",
                "blocked",
                f"{symbol} returned older candles than the recorded position cursor.",
                now,
                f"regressed:{position.id}:{stamp(position.last_bar_at)}",
                {"reason": "regressed_market_data"},
            )
            continue
        unseen = [b for b in bars if utc(b.start) > utc(position.last_bar_at)]
        # If downtime exceeds the supplied candle history, do not invent missed exits.
        path = [utc(position.last_bar_at), *(utc(b.start) for b in unseen)]
        crypto_gap = timeframe == "5Min" and any(
            after - before != timedelta(minutes=5)
            for before, after in zip(path, path[1:], strict=False)
        )
        # Daily candles follow market sessions, not calendar days. Require the
        # stored boundary in this history without inventing weekend/holiday bars.
        daily_gap = (
            timeframe == "1Day"
            and bool(unseen)
            and not any(utc(b.start) == utc(position.last_bar_at) for b in bars)
        )
        if crypto_gap or daily_gap:
            position.mark_at = None
            event(
                db,
                "RISK-01",
                "blocked",
                f"{symbol} has a gap in the held-position candle history.",
                now,
                f"gap:{position.id}:{stamp(position.last_bar_at)}",
                {"reason": "history_gap"},
            )
            continue
        for bar in unseen:
            stop_hit, target_hit = bar.low <= position.stop_price, bar.high >= position.target_price
            if stop_hit:
                _close(
                    db,
                    account,
                    position,
                    min(position.stop_price, bar.open),
                    bar,
                    "stop_first_ambiguous_bar" if target_hit else "stop_loss",
                    now,
                )
                break
            if target_hit:
                _close(db, account, position, position.target_price, bar, "take_profit", now)
                break
            position.last_bar_at = bar.start
        if position.closed_at is None:
            position.mark_price = bars[-1].close
            position.mark_at = bars[-1].start
            position.last_bar_at = bars[-1].start
    db.flush()


def _open_candidate(
    db: Session,
    account: PaperAccountRow,
    analysis: PaperAnalysisRow,
    bar: Bar,
    now: datetime,
    enabled_codes: set[str],
) -> None:
    pending = analysis.pending
    if not pending:
        return
    signal_at = datetime.fromisoformat(pending["signal_at"])
    if utc(bar.start) <= utc(signal_at):
        return
    signal_id = pending["signal_id"]
    analysis.pending = None  # One deterministic attempt per candidate, including risk veto.
    reason = None
    if not fresh(bar.start, now, analysis.timeframe):
        reason = "stale_or_future_entry_bar"
    elif utc(now) > datetime.fromisoformat(pending["expires_at"]):
        reason = "setup_expired"
    elif analysis.agent_code not in enabled_codes:
        reason = "desk_paused_or_disabled"
    elif analysis.agent_code == "DAY-01":
        reason = "shared_crypto_scan_no_duplicate_order"
    elif _positions(db) and any(p.symbol == analysis.symbol for p in _positions(db)):
        reason = "instrument_already_held"
    snapshot = _limits(db, account, now)
    if snapshot["risk"]["halted"]:
        reason = snapshot["risk"]["reason"]
    price, stop, target = (
        money(bar.close * (1 + SLIPPAGE)),
        D(pending["stop"]),
        D(pending["target"]),
    )
    if not stop < price < target:
        reason = "setup_invalidated_before_entry"
    quantity = ZERO
    if reason is None:
        equity = D(snapshot["equity"])
        exposure = D(snapshot["market_value"])
        # Include estimated entry/stop-side costs in the risk sizing, never borrowed cash.
        risk_per_unit = price - stop * (1 - SLIPPAGE) + (price + stop) * FEE
        reward_per_unit = target * (1 - SLIPPAGE) - price - (price + target) * FEE
        if risk_per_unit <= 0 or reward_per_unit / risk_per_unit < D("1.5"):
            reason = "reward_after_costs_below_minimum"
        else:
            notional_cap = min(
                equity * D(POLICY["max_position_fraction"]),
                max(ZERO, equity * D(POLICY["max_gross_fraction"]) - exposure),
                account.cash / (1 + FEE),
            )
            quantity = min(
                equity * D(POLICY["risk_fraction"]) / risk_per_unit, notional_cap / price
            )
            step = D("0.00000001") if "/" in analysis.symbol else D(1)
            quantity = quantity.quantize(step, rounding=ROUND_DOWN)
            if quantity <= 0 or quantity * price < D("1"):
                reason = "cash_or_exposure_limit"
    decision = "paper entry approved" if reason is None else reason.replace("_", " ")
    event(
        db,
        "RISK-01",
        "risk_checked",
        f"{analysis.symbol}: {decision}.",
        now,
        f"risk:{signal_id}",
        {"symbol": analysis.symbol, "approved": reason is None, "reason": reason},
    )
    if reason is not None:
        return
    fee = money(price * quantity * FEE)
    if money(price * quantity + fee) > account.cash:
        return
    position = PaperBookPositionRow(
        id=uuid.uuid4(),
        account_id=ACCOUNT_ID,
        agent_code=analysis.agent_code,
        symbol=analysis.symbol,
        timeframe=analysis.timeframe,
        source_id=analysis.source_id,
        quantity=quantity,
        entry_price=price,
        stop_price=stop,
        target_price=target,
        entry_fee=fee,
        mark_price=bar.close,
        mark_at=bar.start,
        last_bar_at=bar.start,
        opened_at=now,
        closed_at=None,
    )
    db.add(position)
    db.flush()
    account.cash = money(account.cash - money(price * quantity) - fee)
    account.fees = money(account.fees + fee)
    account.updated_at = now
    db.add(
        PaperTradeRow(
            id=uuid.uuid4(),
            account_id=ACCOUNT_ID,
            position_id=position.id,
            idempotency_key=f"entry:{signal_id}",
            agent_code=analysis.agent_code,
            symbol=analysis.symbol,
            side="buy",
            quantity=quantity,
            price=price,
            fee=fee,
            realized_pnl=ZERO,
            reason=FILL_METHOD,
            source_id=analysis.source_id,
            bar_at=bar.start,
            created_at=now,
        )
    )
    event(
        db,
        analysis.agent_code,
        "paper_fill_recorded",
        f"{analysis.symbol} simulated entry recorded with fees and slippage.",
        now,
        f"entry:{signal_id}",
        {"position_id": str(position.id), "method": FILL_METHOD},
    )
    db.flush()


def analysis_snapshot(row: PaperAnalysisRow) -> dict:
    return {
        "id": str(row.id),
        "agent_code": row.agent_code,
        "symbol": row.symbol,
        "timeframe": row.timeframe,
        "source_id": row.source_id,
        "data_at": stamp(row.data_at),
        "created_at": stamp(row.created_at),
        "status": row.status,
        "summary": row.summary,
        "details": row.details,
    }


def cycle_book(db: Session, feeds: Any, now: datetime) -> dict:
    """Single transaction, called under the worker's advisory lock. Never commits."""
    account = account_row(db, now, lock=True)
    enabled = {a.code for a in db.scalars(select(AgentRow).where(AgentRow.status == "enabled"))}
    fetched: dict[tuple[str, str], tuple[Bar, ...]] = {}
    source_status: dict[str, dict] = {}
    # Fetch once per source/symbol; the provider also caches across worker cycles.
    for _code, symbol, timeframe in UNIVERSE:
        key = (symbol, timeframe)
        if key in fetched:
            continue
        try:
            if feeds is None:
                raise ValueError("market_feed_not_configured")
            bars = tuple(feeds(symbol, timeframe))
            result = analyze(bars, now=now, timeframe=timeframe)
            if result["status"] == "unavailable":
                fetched[key] = ()
                source_status[symbol] = {
                    "state": "blocked",
                    "reason": result.get("reason"),
                    "data_at": result.get("as_of"),
                }
            else:
                fetched[key] = bars
                source_status[symbol] = {
                    "state": "current",
                    "reason": None,
                    "data_at": stamp(bars[-1].start),
                }
        except Exception as exc:
            fetched[key] = ()
            # No exception bodies or response text are persisted: they can contain credentials.
            reason = getattr(exc, "reason", "market_data_unavailable")
            if (
                not isinstance(reason, str)
                or len(reason) > 80
                or not reason.replace("_", "").isalnum()
            ):
                reason = "market_data_unavailable"
            source_status[symbol] = {"state": "blocked", "reason": reason, "data_at": None}
    for (symbol, timeframe), bars in fetched.items():
        _mark_and_exit(db, account, symbol, bars, timeframe, now)
    _limits(db, account, now)
    for code, symbol, timeframe in UNIVERSE:
        row = db.scalar(
            select(PaperAnalysisRow).where(
                PaperAnalysisRow.agent_code == code,
                PaperAnalysisRow.symbol == symbol,
                PaperAnalysisRow.timeframe == timeframe,
            )
        )
        if row is None:
            row = PaperAnalysisRow(
                id=uuid.uuid4(),
                agent_code=code,
                symbol=symbol,
                timeframe=timeframe,
                source_id=source_for(symbol),
                data_at=None,
                created_at=now,
                status="unavailable",
                summary="Waiting for a completed market-data scan.",
                details={},
                pending=None,
            )
            db.add(row)
        bars = fetched[(symbol, timeframe)]
        latest = bars[-1].start if bars else None
        regressed = bool(
            latest is not None and row.data_at is not None and utc(latest) < utc(row.data_at)
        )
        if regressed:
            source_status[symbol] = {
                "state": "blocked",
                "reason": "regressed_market_data",
                "data_at": stamp(latest),
            }
        if not bars or regressed:
            row.status, row.created_at = "unavailable", now
            reason = source_status[symbol]["reason"] or "market_data_unavailable"
            row.summary = f"{symbol}: {reason.replace('_', ' ')}. No new simulated entry."
            row.details = {"reason": reason, "strategy_id": "SR-CANDLE-01", "experimental": True}
            row.pending = None
            continue
        # Pending setup comes from a previous committed scan; never execute its own candle.
        _open_candidate(db, account, row, bars[-1], now, enabled)
        new_candle = row.data_at is None or utc(latest) > utc(row.data_at)
        if not new_candle and row.status != "unavailable":
            continue
        result = analyze(bars, now=now, timeframe=timeframe)
        row.data_at, row.created_at = latest, now
        row.status, row.summary, row.details = result["status"], result["summary"], result
        signal_id = f"{code}:{symbol}:{timeframe}:{stamp(latest)}:SR-CANDLE-01"
        if (
            result["status"] == "eligible"
            and new_candle
            and code in enabled
            and not account.paused
            and code != "DAY-01"
        ):
            ttl = timedelta(minutes=15) if timeframe == "5Min" else timedelta(days=5)
            row.pending = {
                "signal_id": signal_id,
                "signal_at": stamp(latest),
                "created_at": stamp(now),
                "expires_at": stamp(now + ttl),
                "stop": result["stop"],
                "target": result["target"],
            }
        event(
            db,
            code,
            "setup_detected" if result["status"] == "eligible" else "scan_completed",
            f"{symbol} {timeframe}: {result['summary']}",
            now,
            f"scan:{signal_id}",
            {
                "symbol": symbol,
                "status": result["status"],
                "source_id": row.source_id,
                "data_at": stamp(latest),
            },
        )
    account.updated_at = now
    db.flush()
    return {
        "account": _limits(db, account, now),
        "source_status": source_status,
        "analyses": [analysis_snapshot(r) for r in db.scalars(select(PaperAnalysisRow))],
    }
