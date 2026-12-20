"""The `cron` section of the Planning (plan A3a C11 to C14; ADR-028 I3, I5).

One `CronReader` per application (`app.state.cron`), `None` when the setting is absent: the
section is then `disabled` and nothing is touched. The reader keeps the outcome of its last
attempt and of its last good read, in memory only, already filtered and masked; the files are
read at most once per 30 s, under a lock (the route runs in the thread pool: two simultaneous
requests read once). One clock: the Planning's (`context.measured`), so `measured_at` is the
instant of the read and `checked_at` the instant of the request.

`executions.db` is never opened nor even `lstat`-ed in A3a (ADR-028 addendum of 2026-12-20,
plan C7 option b): `executions` is `disabled` with a fixed code and each item's `runs` is null.
The reader catches its own `OSError`, `ValueError` and `RecursionError`; anything else is a
bug and stays a 500. Logs carry fixed words and an exception class, never a path, a value or a
job id.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from nexus.cron_hermes.jobs_reader import JobsFailed, read_jobs
from nexus.cron_hermes.settings import (
    REFUSED,
    CronDirMissing,
    CronDirRefused,
    CronSettings,
    check_dir,
    checked_dir,
)
from nexus.cron_hermes.ticker import read_ticker
from nexus.planning.window import utc

if TYPE_CHECKING:
    from nexus.planning.sections import SectionContext
    from nexus.planning.window import Window

log = logging.getLogger("nexus.cron_hermes")

SOURCE = "hermes-cron"
TTL = timedelta(seconds=30)
OK, DISABLED, UNAVAILABLE, UNKNOWN = "ok", "disabled", "unavailable", "unknown"
UNAVAILABLE_CODES = frozenset({"cron_dir_missing", "cron_dir_refused", "jobs_missing"})
EXECUTIONS_OFF = {"state": DISABLED, "code": "executions_not_read", "covered_since": None,
                  "complete": False}
TICKER_OFF = {"heartbeat_at": None, "last_success_at": None}
# The fields only this section has, empty: kept by an `unknown` answer of the runner.
CRON_EMPTY = {"stale": False, "skipped": 0, "executions": EXECUTIONS_OFF, "ticker": TICKER_OFF}


@dataclass(frozen=True)
class Outcome:
    measured: datetime
    code: str | None = None  # None: read
    items: list[dict] = field(default_factory=list)
    total: int = 0
    truncated: bool = False
    skipped: int = 0
    ticker: dict = field(default_factory=lambda: dict(TICKER_OFF))


def _state_of(code: str | None) -> str:
    if code is None:
        return OK
    return UNAVAILABLE if code in UNAVAILABLE_CODES else UNKNOWN


class CronReader:
    def __init__(self, configured: Path) -> None:
        self._configured = configured
        self._lock = threading.Lock()
        self._last: Outcome | None = None
        self._good: Outcome | None = None

    @classmethod
    def configured(cls, settings: CronSettings) -> CronReader | None:
        """None when off; a refused folder stops the start (a missing one does not)."""
        if settings.hermes_dir is None:
            return None
        refused = False
        try:
            check_dir(settings.hermes_dir)
        except CronDirMissing:
            pass
        except CronDirRefused:
            refused = True
        if refused:
            raise ValueError(REFUSED)
        return cls(settings.hermes_dir)

    def section(self, measured: datetime, window: Window) -> dict:
        with self._lock:
            last = self._last
            # Only a newer request past the TTL reads again: a request measured before the
            # cached read (delayed in the sections before this one) is served the cache, which
            # never moves back in time.
            if last is None or utc(measured) - utc(last.measured) > TTL:
                last = self._last = self._refresh(measured)
                if last.code is None:
                    self._good = last
            good = self._good
        shown, stale = last, False
        if last.code is not None and good is not None:
            shown, stale = good, True
        elif last.code is not None:
            shown = Outcome(measured)  # nothing measured but the failure
        return {
            "source": SOURCE, "measured_at": shown.measured.isoformat(),
            "checked_at": measured.isoformat(), "state": _state_of(last.code),
            "code": last.code, "stale": stale, "window": window.shown(),
            "items": list(shown.items), "total": shown.total, "truncated": shown.truncated,
            "skipped": shown.skipped, "executions": dict(EXECUTIONS_OFF),
            "ticker": dict(shown.ticker),
        }

    def _same_folder(self, ident: tuple[int, int]) -> bool:
        """The folder checked again after the reads, with the identity it had before them.
        A swap and a swap back, both within the reads, are not seen (a known limit)."""
        try:
            return checked_dir(self._configured)[1] == ident
        except (CronDirMissing, CronDirRefused):
            return False

    def _refresh(self, measured: datetime) -> Outcome:
        code, name = None, None
        try:
            folder, ident = checked_dir(self._configured)
        except CronDirMissing:
            code = "cron_dir_missing"
        except CronDirRefused:
            code = "cron_dir_refused"
        if code is None:
            try:
                read = read_jobs(folder, measured)
                ticker = read_ticker(folder)
            except JobsFailed as exc:
                code = exc.code
            except (OSError, ValueError, RecursionError) as exc:
                code, name = "jobs_unreadable", type(exc).__name__
        if code is None and not self._same_folder(ident):
            code = "cron_dir_refused"  # swapped during the reads: what was read is dropped
        if code is not None:
            if name is None:
                log.warning("cron : %s", code)
            else:
                log.warning("cron : %s (%s)", code, name)
            return Outcome(measured, code)
        return Outcome(measured, None, read.items, read.total, read.truncated, read.skipped,
                       ticker)


def read_cron(context: SectionContext) -> dict:
    """The section, `disabled` without the setting (nothing measured but the request)."""
    if context.cron is None:
        return {
            "source": SOURCE, "measured_at": context.measured.isoformat(),
            "checked_at": context.measured.isoformat(), "state": DISABLED, "code": None,
            "stale": False, "window": context.window.shown(), "items": [], "total": 0,
            "truncated": False, "skipped": 0, "executions": dict(EXECUTIONS_OFF),
            "ticker": dict(TICKER_OFF),
        }
    return context.cron.section(context.measured, context.window)
