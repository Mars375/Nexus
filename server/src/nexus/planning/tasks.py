"""The `tasks` section of the Planning (plan A2a P4): due dates and follow-ups of open tasks.

A task neither `done` nor `dropped`, whatever its status, gives a `due` item for `due_at` and a
`follow_up` item for `follow_up_at`. An instant strictly before the measured one is `overdue`,
without a lower bound; at or after it, inside the window, it is an item; elsewhere, nowhere.
The status is shown, so that the follow-up of a blocked task stands out. Nexus follows up on
nothing by itself (ADR-012): this is what is planned, not what will be done.

One query on stored values; the window and the overdue split are judged in Python on instants.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import or_, select

from nexus.models import Task
from nexus.planning.items import cut, entry
from nexus.planning.window import utc

if TYPE_CHECKING:
    from nexus.planning.sections import SectionContext

CLOSED = ("done", "dropped")
# The fields only this section has, empty: an `unknown` answer keeps them.
TASKS_EMPTY = {"overdue": [], "overdue_total": 0, "overdue_truncated": False}


def read_tasks(context: SectionContext) -> dict:
    measured, window = context.measured, context.window
    rows = context.session.scalars(
        select(Task).where(Task.status.not_in(CLOSED),
                           or_(Task.due_at.is_not(None), Task.follow_up_at.is_not(None))))
    listed: list[tuple[datetime, int, dict]] = []
    overdue: list[tuple[datetime, int, dict]] = []
    for task in rows:
        for kind, at in (("due", task.due_at), ("follow_up", task.follow_up_at)):
            if at is None:
                continue
            item = (at, task.id, entry(kind, at, task.ref, task.title, task.status,
                                       task.lead_agent))
            if utc(at) < utc(measured):
                overdue.append(item)
            elif window.contains(at):
                listed.append(item)
    return {"source": "nexus.db", "measured_at": measured.isoformat(), "state": "ok",
            "code": None, "window": window.shown(), **cut(listed), **cut(overdue, "overdue")}
