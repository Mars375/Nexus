"""Shared helpers of the Planning tests (Phase 4, PR A2a, #260): tasks created through the API,
dates and statuses set in the database, a frozen clock."""

from __future__ import annotations

from datetime import datetime

from inbox_support import number
from sqlalchemy import update

from nexus.models import Task

ITEM_KEYS = {"kind", "at", "day", "ref", "title", "status", "agent"}


def new_task(client, title="Tâche", **fields) -> str:
    """A task created through the API; `due_at`/`follow_up_at` given as datetimes."""
    body = {"title": title, "objective": "Livrer", "status": "todo", "next_action": "Avancer"}
    for key, value in fields.items():
        body[key] = value.isoformat() if isinstance(value, datetime) else value
    res = client.post("/api/tasks", json=body)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def set_task(client, ref: str, **values) -> None:
    """Written in the database: a status or a date the transitions would not allow directly."""
    with client.app.state.sessionmaker() as session:
        session.execute(update(Task).where(Task.id == number(ref)).values(**values))
        session.commit()


def freeze(monkeypatch, instant: datetime) -> datetime:
    """The Planning reads its clock in one place: `nexus.planning.sections.now`."""
    monkeypatch.setattr("nexus.planning.sections.now", lambda: instant)
    return instant


def planning(client, **params) -> dict:
    res = client.get("/api/planning", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def kinds_refs(listed: list[dict]) -> list[tuple[str, str]]:
    return [(item["kind"], item["ref"]) for item in listed]
