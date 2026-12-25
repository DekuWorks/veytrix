"""Company filings from SEC EDGAR, stored as source events. Read only.

EDGAR is free and needs no key, but it asks every client to name a contact, so
nothing is requested until `VEYTRIX_SEC_CONTACT` is set. Titles are built from
the fixed list below and validated fields. No free text from EDGAR is stored,
so a filing cannot carry an instruction into a desk's prompt.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.orm import Session

from veytrix_api.models import SourceEventRow

logger = logging.getLogger("veytrix")

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/"
FORMS = frozenset({"10-K", "10-Q", "8-K"})
PER_COMPANY = 5
REFRESH = timedelta(hours=6)
RETRY = timedelta(minutes=30)
MAX_BYTES = 20_000_000
_ACCESSION = re.compile(r"^\d{10}-\d{2}-\d{6}$")
_CONTACT = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    cik: int


COMPANIES = (
    Company("AAPL", "Apple", 320193),
    Company("MSFT", "Microsoft", 789019),
    Company("NVDA", "NVIDIA", 1045810),
)


class FilingsUnavailable(Exception):
    """EDGAR did not return a usable filing list."""


@dataclass(frozen=True)
class Filing:
    title: str
    source: str
    event_time: datetime
    first_public_at: datetime


def contact_from_environment() -> str | None:
    value = os.environ.get("VEYTRIX_SEC_CONTACT", "").strip()
    return value if len(value) <= 120 and _CONTACT.fullmatch(value) else None


def parse_filings(payload: object, company: Company) -> list[Filing]:
    """Return the newest 10-K, 10-Q and 8-K filings, newest first."""

    if not isinstance(payload, dict) or str(payload.get("cik", "")).lstrip("0") != str(company.cik):
        raise FilingsUnavailable("EDGAR answered for a different company.")
    filings = payload.get("filings")
    recent = filings.get("recent") if isinstance(filings, dict) else None
    names = ("form", "accessionNumber", "filingDate", "acceptanceDateTime")
    columns = [recent.get(name) if isinstance(recent, dict) else None for name in names]
    if not all(isinstance(column, list) for column in columns):
        raise FilingsUnavailable("EDGAR returned no recent filings.")
    found: list[Filing] = []
    for form, accession, filed, accepted in zip(*columns, strict=False):
        if form not in FORMS:
            continue
        if not isinstance(accession, str) or not _ACCESSION.fullmatch(accession):
            raise FilingsUnavailable("An EDGAR accession number was malformed.")
        try:
            filed_on = date.fromisoformat(filed)
            public_at = datetime.fromisoformat(accepted)
        except (TypeError, ValueError) as exc:
            raise FilingsUnavailable("An EDGAR date was malformed.") from exc
        if public_at.tzinfo is None:
            raise FilingsUnavailable("An EDGAR time had no timezone.")
        found.append(
            Filing(
                title=f"{company.ticker} {company.name} {form} filed {filed_on.isoformat()}",
                source=ARCHIVE_URL.format(cik=company.cik, folder=accession.replace("-", "")),
                event_time=public_at.astimezone(UTC),
                first_public_at=public_at.astimezone(UTC),
            )
        )
    found.sort(key=lambda item: item.first_public_at, reverse=True)
    return found[:PER_COMPANY]


def fetch_filings(company: Company, contact: str, *, opener: Callable = urlopen) -> list[Filing]:
    request = Request(
        SUBMISSIONS_URL.format(cik=company.cik),
        headers={"Accept": "application/json", "User-Agent": f"Veytrix research {contact}"},
        method="GET",
    )
    try:
        with opener(request, timeout=15) as response:
            body = response.read(MAX_BYTES + 1)
    except OSError as exc:  # HTTPError, URLError and TimeoutError are all OSError.
        raise FilingsUnavailable("EDGAR could not be read.") from exc
    if len(body) > MAX_BYTES:
        raise FilingsUnavailable("The EDGAR response was too large.")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise FilingsUnavailable("EDGAR returned data that was not JSON.") from exc
    return parse_filings(payload, company)


def store_filings(db: Session, filings: list[Filing], *, now: datetime) -> int:
    """Insert filings that are not stored yet. The archive URL identifies each one."""

    if not filings:
        return 0
    known = set(
        db.scalars(
            select(SourceEventRow.source).where(
                SourceEventRow.source.in_([item.source for item in filings])
            )
        )
    )
    fresh = [item for item in filings if item.source not in known]
    for item in fresh:
        db.add(
            SourceEventRow(
                id=uuid.uuid4(),
                title=item.title,
                source=item.source,
                event_time=item.event_time,
                first_public_at=item.first_public_at,
                recorded_at=now,
            )
        )
    db.flush()
    return len(fresh)


class FilingsRefresher:
    """Reads each company every six hours. A failure waits half an hour."""

    def __init__(
        self,
        contact: str,
        *,
        opener: Callable = urlopen,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._contact = contact
        self._opener = opener
        self._clock = clock
        self._due: dict[str, datetime] = {}

    def __call__(self, db: Session) -> int:
        """Store what is due and commit. EDGAR problems are logged, never raised."""

        added = 0
        for company in COMPANIES:
            now = self._clock()
            if now < self._due.get(company.ticker, now):
                continue
            self._due[company.ticker] = now + RETRY
            try:
                filings = fetch_filings(company, self._contact, opener=self._opener)
            except FilingsUnavailable as exc:
                logger.warning("sec filings skipped", extra={"reason": str(exc)})
                continue
            added += store_filings(db, filings, now=now)
            db.commit()
            self._due[company.ticker] = now + REFRESH
        return added
