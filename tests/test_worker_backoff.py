"""The worker outlives a database outage. Any other failure still stops it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from veytrix_api.worker import backoff_seconds, loop


def _outage() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("connection refused"))


def test_backoff_doubles_and_stops_at_a_minute() -> None:
    assert [backoff_seconds(n) for n in (1, 2, 3, 6, 7, 500)] == [1, 2, 4, 32, 60, 60]


def _run(outcomes: list[Exception | None]) -> list[float]:
    """Run one cycle per outcome and return the seconds waited after each."""

    waits: list[float] = []
    remaining = list(outcomes)

    def cycle(_engine, _worker_id) -> None:
        waits.append(0.0)
        outcome = remaining.pop(0)
        if outcome is not None:
            raise outcome

    def sleep(seconds: float) -> None:
        waits[-1] += seconds

    loop(
        SimpleNamespace(),
        "test",
        stopped=lambda: not remaining and waits[-1] >= 60 or (not remaining and waits[-1] == 2),
        sleep=sleep,
        cycle=cycle,
    )
    return waits


def test_outage_waits_longer_each_time_and_recovery_resets_it() -> None:
    assert _run([_outage(), _outage(), _outage(), None, _outage(), None]) == [1, 2, 4, 2, 1, 2]


def test_missing_table_waits_for_the_migration() -> None:
    missing = ProgrammingError("SELECT 1", {}, SimpleNamespace(sqlstate="42P01"))

    assert _run([missing, None]) == [1, 2]


def test_other_errors_are_not_hidden() -> None:
    with pytest.raises(ZeroDivisionError):
        _run([ZeroDivisionError()])
    with pytest.raises(ProgrammingError):
        _run([ProgrammingError("SELECT", {}, SimpleNamespace(sqlstate="42601"))])


def test_stop_interrupts_a_long_wait() -> None:
    slept: list[float] = []

    def cycle(_engine, _worker_id) -> None:
        raise _outage()

    loop(
        SimpleNamespace(),
        "test",
        stopped=lambda: len(slept) >= 3,
        sleep=slept.append,
        cycle=cycle,
    )
    assert len(slept) == 3
