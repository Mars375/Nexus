"""The Planning as an ordered set of sections, read at one instant (ADR-028 I3; plan A2a P7).

The contract of the Inbox sections (`nexus.inbox.sections`, plan A1a A2, A8, A9), plus the
window each section repeats. A section that fails does not stop the others: only a database
error is caught, and it is logged with fixed words (no SQL, no parameter, no exception text).
Any other exception is a bug and stays a 500. The runner is a copy of the Inbox one, not a shared
module: the Inbox keeps its registry, its log and its tests unchanged.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus.clock import now
from nexus.conversations import passes
from nexus.cron_hermes.section import CRON_EMPTY, CronReader, read_cron
from nexus.cron_hermes.section import SOURCE as CRON_SOURCE
from nexus.planning.asks import read_asks
from nexus.planning.tasks import TASKS_EMPTY, read_tasks
from nexus.planning.window import Window, window_of

log = logging.getLogger("nexus.planning")

OK, DISABLED, UNAVAILABLE, UNKNOWN = "ok", "disabled", "unavailable", "unknown"


@dataclass(frozen=True)
class SectionContext:
    session: Session
    actor: str  # the token's actor, always a human (checked by the router)
    measured: datetime
    window: Window
    # The Hermes cron reader (`app.state.cron`), None when its setting is absent (PR A3a).
    cron: CronReader | None = None


@dataclass(frozen=True)
class Section:
    name: str
    source: str
    read: Callable[[SectionContext], dict]
    # The section's own fields, empty, added to an `unknown` answer so that it keeps its shape.
    empty: Mapping[str, Any] = field(default_factory=dict)


SECTIONS: tuple[Section, ...] = (
    Section("tasks", "nexus.db", read_tasks, TASKS_EMPTY),
    Section("asks", "nexus.db", read_asks),
    # Last: it reads files, not `nexus.db`, and catches its own errors (plan A3a C14).
    Section("cron", CRON_SOURCE, read_cron, CRON_EMPTY),
)


def unknown_section(section: Section, context: SectionContext, code: str) -> dict:
    return {
        "source": section.source, "measured_at": context.measured.isoformat(), "state": UNKNOWN,
        "code": code, "window": context.window.shown(), "items": [], "total": 0,
        "truncated": False, **section.empty,
    }


def run_sections(context: SectionContext) -> dict:
    """Every section in order; `SECTIONS` is read at each call (the tests replace it)."""
    answer: dict[str, dict] = {}
    registry = SECTIONS
    for index, section in enumerate(registry):
        try:
            answer[section.name] = section.read(context)
        except SQLAlchemyError as exc:
            code, name = _describe(exc)
            log.warning("planning : section %s illisible (%s, %s)", section.name, code, name)
            answer[section.name] = unknown_section(section, context, code)
            if index < len(registry) - 1:
                _reopen(context.session)
    return answer


def _describe(exc: SQLAlchemyError) -> tuple[str, str]:
    """A fixed code and the driver's error name: never the SQL, a parameter or the message."""
    orig = getattr(exc, "orig", None)
    name = getattr(orig, "sqlite_errorname", None) or type(orig or exc).__name__
    return passes.db_code(exc), name


def _reopen(session: Session) -> None:
    """A new read transaction for the next sections (they no longer share the instant of the
    sections before). If it fails, the answer stays a 200: a next section that needs the base
    fails in its own `unknown` entry, one that does not answers `ok`."""
    try:
        session.rollback()
        session.connection().exec_driver_sql("BEGIN")
    except SQLAlchemyError as exc:
        code, name = _describe(exc)
        log.warning("planning : reprise de la lecture impossible (%s, %s)", code, name)


def snapshot(session: Session, actor: str, first: date | None, days: int,
             cron: CronReader | None = None) -> dict:
    """One read transaction, one clock reading (the default day comes from it), every section;
    nothing is written."""
    # pysqlite opens no transaction before a SELECT: without an explicit BEGIN each read would
    # see its own state of the database. SQLite fixes the snapshot at the first SELECT.
    session.connection().exec_driver_sql("BEGIN")
    measured = now()
    return run_sections(SectionContext(session, actor, measured,
                                       window_of(first, days, measured), cron))
