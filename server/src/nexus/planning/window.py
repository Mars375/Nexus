"""The Planning window, in Europe/Paris days (ADR-028 I7, rule 8; plan A2a P1).

`[from 00:00 Paris, from + days 00:00 Paris[`: the arithmetic is done on dates, then each
midnight is localised (midnight always exists in Paris: the clock changes at 2 and 3 a.m.), so a
day lasts 23 or 25 hours across a change. Instants are compared in UTC: two instants that share
the Paris zone would compare by wall clock and ignore `fold` (the repeated hour of autumn).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from nexus.clock import TZ

DAYS_DEFAULT, DAYS_MAX = 14, 62
# Fixed bounds: no `date` overflow at `from + days`, and no clock reading at validation.
FROM_MIN, FROM_MAX = date(2000, 1, 1), date(2999, 12, 31)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
INVALID_DAY = "un jour AAAA-MM-JJ entre 2000-01-01 et 2999-12-31 est attendu"


def parse_day(value: object) -> date:
    """`AAAA-MM-JJ` exactly (`date.fromisoformat` alone accepts `20261219`); fixed words only."""
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(INVALID_DAY)
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ValueError(INVALID_DAY) from None
    if not FROM_MIN <= day <= FROM_MAX:
        raise ValueError(INVALID_DAY)
    return day


def utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def paris_day(value: datetime) -> str:
    return value.astimezone(TZ).date().isoformat()


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=TZ)


@dataclass(frozen=True)
class Window:
    first: date
    days: int
    start: datetime
    end: datetime

    def contains(self, instant: datetime) -> bool:
        return utc(self.start) <= utc(instant) < utc(self.end)

    def shown(self) -> dict:
        return {"from": self.first.isoformat(), "days": self.days,
                "start": self.start.isoformat(), "end": self.end.isoformat()}


def window_of(first: date | None, days: int, measured: datetime) -> Window:
    """`first` absent: the Paris day of the one clock reading of the snapshot."""
    first = first if first is not None else measured.astimezone(TZ).date()
    return Window(first, days, _midnight(first), _midnight(first + timedelta(days=days)))
