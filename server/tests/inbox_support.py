"""Shared helpers of the Inbox tests (Phase 4, PR A1a, #260): asks created through the API,
deadlines and receptions set in the database, forged approvals, a frozen clock."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from nexus.clock import TZ
from nexus.models import Approval, Event

_ids = itertools.count(1)


def secret() -> str:
    """A fake GitHub token, built at run time (never written whole in the sources)."""
    return "ghp_" + "A" * 36


def detail(res) -> dict:
    return res.json()["detail"]


def publish(client, kind="question", actor="mnema", **fields) -> dict:
    n = next(_ids)
    body = {"id": f"evt_inbox_{n}", "at": "2026-12-01T09:00:00+01:00", "actor": actor,
            "kind": kind, "subject": f"Demande {n}"} | fields
    res = client.post("/api/events", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def ask_loic(client, kind="question", actor="mnema", **fields) -> dict:
    """An ask addressed to Loïc; a `needs_human` gets options and a consequence."""
    if kind == "needs_human":
        fields["payload"] = {"options": ["oui", "non"], "consequence": "Publie"} | (
            fields.get("payload") or {})
    fields.setdefault("needs", ["loic"])
    return publish(client, kind, actor=actor, **fields)


def approval_of(ask: dict) -> str:
    """The `nx-appr-<n>` reference an ask opened (its `approval` effect)."""
    [effect] = [e for e in ask["effects"] if e.get("action") == "approval"]
    return effect["approval"]


def number(ref: str) -> int:
    return int(ref.rsplit("-", 1)[1])


def set_expiry(client, approval_ref: str, instant: datetime | None) -> None:
    with client.app.state.sessionmaker() as session:
        session.execute(update(Approval).where(Approval.id == number(approval_ref))
                        .values(expires_at=instant))
        session.commit()


def set_received(client, event_ref: str, instant: datetime) -> None:
    with client.app.state.sessionmaker() as session:
        session.execute(update(Event).where(Event.id == number(event_ref))
                        .values(received_at=instant))
        session.commit()


def forge_approval(client, event_ref: str, kind: str = "question") -> str:
    """A pending approval written by hand on an event the service would not have opened one for."""
    with client.app.state.sessionmaker() as session:
        approval = Approval(request_event_id=number(event_ref), ask_kind=kind, status="pending")
        session.add(approval)
        session.commit()
        return approval.ref


def inbox(client, **params) -> dict:
    res = client.get("/api/inbox", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def freeze(monkeypatch, instant: datetime) -> datetime:
    """The Inbox reads its clock in one place: `nexus.inbox.sections.now`."""
    monkeypatch.setattr("nexus.inbox.sections.now", lambda: instant)
    return instant


def shifted(instant: datetime, **delta) -> datetime:
    """An absolute shift, back in the app zone: a real duration (checklist §7)."""
    return (instant.astimezone(UTC) + timedelta(**delta)).astimezone(TZ)
