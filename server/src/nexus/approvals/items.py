"""One ask as the views show it: the request, its approval and its decision (ADR-019).

Shared by Maintenant (`nexus.now`) and the Inbox (`nexus.inbox.asks`), so that both give the
UI the same shape. Everything returned was masked at ingestion: nothing is masked again here,
and nothing else of the event (raw payload, `needs`, version) is returned.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from nexus.approvals.service import consequence_of, options_of
from nexus.models import Approval, Event

# How long a treated or expired ask stays visible (ADR-019 D7), on a real duration in UTC.
RECENT_WINDOW = timedelta(days=7)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def ask_item(event: Event, approval: Approval | None, answer: Event | None,
             status: str | None) -> dict:
    """`status` is the effective status of `approval`, judged by the caller at its instant."""
    return {
        "event": event.ref, "agent": event.actor, "kind": event.kind, "subject": event.subject,
        "task": f"nx-task-{event.task_id}" if event.task_id is not None else None,
        "at": _iso(event.at), "received_at": _iso(event.received_at),
        "body": event.body, "options": options_of(event.payload),
        "consequence": consequence_of(event.payload),
        "approval": None if approval is None else {
            "ref": approval.ref, "status": status, "expires_at": _iso(approval.expires_at),
            "decided_by": answer.actor if answer else None,
            "decided_at": _iso(answer.received_at) if answer else None,
        },
    }
