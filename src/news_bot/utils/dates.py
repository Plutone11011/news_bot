from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

ITALIAN_MONTHS: dict[str, int] = {
    "gennaio": 1, "gen": 1,
    "febbraio": 2, "feb": 2,
    "marzo": 3, "mar": 3,
    "aprile": 4, "apr": 4,
    "maggio": 5, "mag": 5,
    "giugno": 6, "giu": 6,
    "luglio": 7, "lug": 7,
    "agosto": 8, "ago": 8,
    "settembre": 9, "set": 9, "sett": 9,
    "ottobre": 10, "ott": 10,
    "novembre": 11, "nov": 11,
    "dicembre": 12, "dic": 12,
}

ITALIAN_DATE_RE = re.compile(
    r"(\d{1,2})\s+"
    r"(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|"
    r"agosto|settembre|ottobre|novembre|dicembre|"
    r"gen|feb|mar|apr|mag|giu|lug|ago|set|sett|ott|nov|dic)"
    r"\s+(\d{4})",
    re.I,
)

_ISO_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})")


def parse_italian_date(text: str | None) -> date | None:
    """Parse an Italian date like "11 settembre 2026" or an ISO ``2026-09-11``.

    Returns ``None`` if no recognisable date is found.
    """
    if not text:
        return None

    iso = _ISO_RE.search(text.strip())
    if iso is not None:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None

    m = ITALIAN_DATE_RE.search(text)
    if m is None:
        return None
    day = int(m.group(1))
    month_name = m.group(2).lower()
    year = int(m.group(3))
    month = ITALIAN_MONTHS.get(month_name)
    if month is None:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


# ----------------------------------------------------------------------
# TZ helpers (zoneinfo optional; hardcoded fallback for Pyodide import gaps)
# ----------------------------------------------------------------------
def _last_sunday(year: int, month: int) -> date:
    # Go to first day of the following month, step back until Sunday
    if month == 12:
        first_of_next = date(year + 1, 1, 1)
    else:
        first_of_next = date(year, month + 1, 1)
    d = first_of_next - timedelta(days=1)
    while d.weekday() != 6:
        d -= timedelta(days=1)
    return d


def _europe_rome_utc_offset(d: date) -> int:
    """Return +1 (CET) or +2 (CEST) for a given Europe/Rome calendar date.

    Transition rules (EU): last Sun March switch to CEST (+2) at 01Z;
    last Sun October switch back to CET (+1) at 01Z.
    """
    dst_start = _last_sunday(d.year, 3)
    dst_end = _last_sunday(d.year, 10)
    if dst_start <= d < dst_end:
        return 2
    return 1


def today_rome() -> date:
    """Return today's date in Europe/Rome, without requiring ``zoneinfo``."""
    utcnow = datetime.now(timezone.utc)
    offset = _europe_rome_utc_offset(utcnow.date())
    rome_dt = utcnow + timedelta(hours=offset)
    return rome_dt.date()
