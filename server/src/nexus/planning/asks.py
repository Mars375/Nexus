"""The `asks` section of the Planning (plan A2a P5): deadlines of the asks that wait for the
reader, inside the window.

The asks of the Inbox (`nexus.inbox.asks`): a `question` or `needs_human` whose approval is stored
`pending` and still effective at the measured instant (`effective_status`: a deadline equal to it
is expired, ADR-019 D4), addressed to the reader by somebody else; here only those with a
deadline in the window. Expired ones and asks without a deadline are left to the Inbox. The item
fields come from `approvals.items.ask_item`, the shape Maintenant and the Inbox already return
(subject masked at ingestion): nothing new is exposed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select

from nexus.approvals.items import ask_item
from nexus.approvals.service import effective_status
from nexus.events.rules import ASK_KINDS
from nexus.models import Approval, Event
from nexus.planning.items import cut, entry
from nexus.planning.window import utc

if TYPE_CHECKING:
    from nexus.planning.sections import SectionContext

# The SQL prefilter compares stored text: a day of margin, the exact judgment is in Python.
_MARGIN = timedelta(days=1)


def read_asks(context: SectionContext) -> dict:
    measured, window = context.measured, context.window
    floor = min(utc(window.start), utc(measured)) - _MARGIN
    rows = context.session.execute(
        select(Event, Approval)
        .join(Approval, Approval.request_event_id == Event.id)
        .where(Event.kind.in_(ASK_KINDS), Approval.status == "pending",
               Approval.expires_at.is_not(None), Approval.expires_at >= floor)
    )
    listed: list[tuple[datetime, int, dict]] = []
    for event, approval in rows:
        # Defensive: `events.service` opens an approval only for a human other than the author.
        if context.actor not in (event.needs or []) or event.actor == context.actor:
            continue
        deadline = approval.expires_at
        if effective_status(approval, measured) != "pending" or not window.contains(deadline):
            continue
        ask = ask_item(event, approval, None, "pending")
        listed.append((deadline, approval.id, entry(
            "ask_due", deadline, ask["approval"]["ref"], ask["subject"], "pending", ask["agent"])))
    return {"source": "nexus.db", "measured_at": measured.isoformat(), "state": "ok",
            "code": None, "window": window.shown(), **cut(listed)}
