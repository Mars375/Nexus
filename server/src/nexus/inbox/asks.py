"""The `asks` section of the Inbox: questions and approvals that wait for the reader (ADR-019,
ADR-028; plan A1a decisions A3 to A6).

Listed in `items`: a `question` or `needs_human` whose approval is stored `pending` and is still
effective at the measured instant (`effective_status`, deadline included: ADR-019 D4), addressed
to the reader (in `needs`) by somebody else. In `expired`: the same, past their deadline, for
7 days (ADR-019 D7), read only (« à redemander par l'agent », D9). Each item has exactly the
shape of an ask of `/api/now` (`approvals.items.ask_item`).

One query; the pending/expired split, the `needs` and author filters, the order and the cut are
done in Python on instants (checklist §7: never on text), hence no SQL `LIMIT`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import or_, select

from nexus.approvals.items import RECENT_WINDOW, ask_item
from nexus.approvals.service import effective_status
from nexus.events.rules import ASK_KINDS
from nexus.models import Approval, Event

if TYPE_CHECKING:
    from nexus.inbox.sections import SectionContext

# The fields only this section has, empty: an `unknown` answer keeps them.
ASKS_EMPTY = {"expired": [], "expired_total": 0, "expired_truncated": False}


def _utc(value: datetime) -> datetime:
    # Instants read back share the Paris zone: compared as they are, two of them would compare
    # by wall clock and ignore `fold` (the repeated hour of the autumn change).
    return value.astimezone(UTC)


def _waiting_key(pair: tuple[Event, Approval]) -> tuple:
    """Soonest deadline first, no deadline last, then the oldest received, then the number."""
    event, approval = pair
    deadline = approval.expires_at
    return (deadline is None, _utc(deadline) if deadline is not None else datetime.min.replace(
        tzinfo=UTC), _utc(event.received_at), approval.id)


def _expired_key(pair: tuple[Event, Approval]) -> tuple:
    """Sorted in reverse: the most recent deadline first, then the highest number."""
    _event, approval = pair
    return (_utc(approval.expires_at), approval.id)


def read_asks(context: SectionContext) -> dict:
    measured = context.measured
    cutoff = _utc(measured) - RECENT_WINDOW  # a real duration, even across a DST change
    rows = context.session.execute(
        select(Event, Approval)
        .join(Approval, Approval.request_event_id == Event.id)
        # Stored values only; the effective status is judged below, never written in SQL. The
        # expired ones older than the window are not even read (same coarse filter as `/now`).
        .where(Event.kind.in_(ASK_KINDS), Approval.status == "pending",
               or_(Approval.expires_at.is_(None), Approval.expires_at >= cutoff))
    )
    waiting: list[tuple[Event, Approval]] = []
    expired: list[tuple[Event, Approval]] = []
    for event, approval in rows:
        # Defensive: `events.service` opens an approval only for a human other than the author.
        if context.actor not in (event.needs or []) or event.actor == context.actor:
            continue
        status = effective_status(approval, measured)
        if status == "pending":
            waiting.append((event, approval))
        elif status == "expired" and _utc(approval.expires_at) >= cutoff:
            expired.append((event, approval))
    waiting.sort(key=_waiting_key)
    expired.sort(key=_expired_key, reverse=True)
    limit = context.limit
    return {
        "source": "nexus.db", "measured_at": measured.isoformat(), "state": "ok", "code": None,
        "items": [ask_item(e, a, None, "pending") for e, a in waiting[:limit]],
        "total": len(waiting), "truncated": len(waiting) > limit,
        "expired": [ask_item(e, a, None, "expired") for e, a in expired[:limit]],
        "expired_total": len(expired), "expired_truncated": len(expired) > limit,
    }
