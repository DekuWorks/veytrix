"""Clear failed sign-in attempts, so the owner can sign in during a lockout.

    railway ssh --service api -- python -m veytrix_api.unlock_login

It deletes failed rows from `private.login_attempts` and prints how many. Rows
for successful sign-ins stay, because they stop a used code from working again.
Sessions and the login itself are not touched, and the limits stay on: new
failures count from zero. No route imports this module.
"""

from __future__ import annotations

import sys

from sqlalchemy import delete, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from veytrix_api.auth import LOGIN_LOCK
from veytrix_api.db import create_db_engine
from veytrix_api.models import LoginAttemptRow
from veytrix_api.settings import BootRefused, get_settings


def clear_failed_attempts(db: Session) -> int:
    """Wait for any sign-in that is being checked, then remove the failures."""

    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOGIN_LOCK})
    removed = db.execute(delete(LoginAttemptRow).where(LoginAttemptRow.succeeded.is_(False)))
    db.commit()
    return removed.rowcount


def main() -> int:
    try:
        engine = create_db_engine(get_settings())
        with Session(engine) as db:
            count = clear_failed_attempts(db)
    except (BootRefused, SQLAlchemyError) as exc:
        # The driver's message can hold the database address, so only the type is shown.
        print(f"Nothing was cleared: {type(exc).__name__}.", file=sys.stderr)
        return 1
    print(f"Failed sign-in attempts cleared: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
