"""The Inbox as an ordered set of sections, read at one instant (ADR-028 I3, I6).

Each section carries its own `source`, `measured_at` and `state`; a section absent from the
answer is not offered by this server yet, `disabled` is offered but not set up, `unknown` is a
read that failed. A section that fails does not stop the others (I3): only a database error is
caught, and it is logged with fixed words (no SQL, no parameter, no exception text). Any other
exception is a bug and stays a 500.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus.clock import now
from nexus.conversations import passes
from nexus.inbox.asks import ASKS_EMPTY, read_asks

log = logging.getLogger("nexus.inbox")

OK, DISABLED, UNAVAILABLE, UNKNOWN = "ok", "disabled", "unavailable", "unknown"


@dataclass(frozen=True)
class SectionContext:
    session: Session
    actor: str  # the token's actor, always a human (checked by the router)
    measured: datetime
    limit: int


@dataclass(frozen=True)
class Section:
    name: str
    source: str
    read: Callable[[SectionContext], dict]
    # The section's own fields, empty, added to an `unknown` answer so that it keeps its shape.
    empty: Mapping[str, Any] = field(default_factory=dict)


SECTIONS: tuple[Section, ...] = (
    Section("asks", "nexus.db", read_asks, ASKS_EMPTY),
)


def unknown_section(section: Section, measured: datetime, code: str) -> dict:
    return {
        "source": section.source, "measured_at": measured.isoformat(), "state": UNKNOWN,
        "code": code, "items": [], "total": 0, "truncated": False, **section.empty,
    }


def run_sections(session: Session, actor: str, measured: datetime, limit: int) -> dict:
    """Every section in order; `SECTIONS` is read at each call (the tests replace it)."""
    context = SectionContext(session, actor, measured, limit)
    answer: dict[str, dict] = {}
    registry = SECTIONS
    for index, section in enumerate(registry):
        try:
            answer[section.name] = section.read(context)
        except SQLAlchemyError as exc:
            code, name = _describe(exc)
            log.warning("inbox : section %s illisible (%s, %s)", section.name, code, name)
            answer[section.name] = unknown_section(section, measured, code)
            if index < len(registry) - 1:
                _reopen(session)
    return answer


def _describe(exc: SQLAlchemyError) -> tuple[str, str]:
    """A fixed code and the driver's error name: never the SQL, a parameter or the message."""
    orig = getattr(exc, "orig", None)
    name = getattr(orig, "sqlite_errorname", None) or type(orig or exc).__name__
    return passes.db_code(exc), name


def _reopen(session: Session) -> None:
    """A new read transaction for the next sections (they no longer share the instant of the
    sections before, plan §8). If it fails, the answer stays a 200: a next section that needs the
    base fails in its own `unknown` entry, one that does not answers `ok`."""
    try:
        session.rollback()
        session.connection().exec_driver_sql("BEGIN")
    except SQLAlchemyError as exc:
        code, name = _describe(exc)
        log.warning("inbox : reprise de la lecture impossible (%s, %s)", code, name)


def snapshot(session: Session, actor: str, limit: int) -> dict:
    """One read transaction, one clock reading, every section; nothing is written."""
    # pysqlite opens no transaction before a SELECT: without an explicit BEGIN each read would
    # see its own state of the database. SQLite fixes the snapshot at the first SELECT.
    session.connection().exec_driver_sql("BEGIN")
    measured = now()
    return run_sections(session, actor, measured, limit)
