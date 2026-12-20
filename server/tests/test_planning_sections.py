"""The Planning as a set of sections (Phase 4, plan A2a P2, P7): the empty state, one instant for
every section, a failing section that leaves the others answering, a read that writes nothing,
a constant cost."""

import logging
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from inbox_support import approval_of, ask_loic, set_expiry
from planning_support import freeze, new_task, planning
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from nexus import live
from nexus.clock import TZ, now
from nexus.models import Approval, Event, Task
from nexus.planning import sections

NOW = datetime(2026, 12, 19, 10, tzinfo=TZ)
WINDOW = {"from": "2026-12-19", "days": 14, "start": "2026-12-19T00:00:00+01:00",
          "end": "2027-01-02T00:00:00+01:00"}


def section_of(name: str) -> sections.Section:
    [section] = [s for s in sections.SECTIONS if s.name == name]
    return section


def test_an_empty_base_is_an_honest_ok(client, monkeypatch):
    freeze(monkeypatch, NOW)

    body = planning(client)

    # `cron` is offered but not set up here: `disabled` (PR A3a, test_cron_hermes_section.py).
    assert list(body) == ["tasks", "asks", "cron"]
    assert body["cron"]["state"] == "disabled"
    common = {"source": "nexus.db", "measured_at": NOW.isoformat(), "state": "ok", "code": None,
              "window": WINDOW, "items": [], "total": 0, "truncated": False}
    assert body["tasks"] == common | {"overdue": [], "overdue_total": 0,
                                      "overdue_truncated": False}
    assert body["asks"] == common


def test_every_section_reads_the_same_instant(client, monkeypatch):
    freeze(monkeypatch, NOW)
    seen = new_task(client, "Déjà là", due_at=NOW + timedelta(days=1))

    def commit_midway(context):
        # SQLite fixes the snapshot at the first SELECT of the transaction, not at BEGIN.
        context.session.execute(select(Task.id)).all()
        new_task(client, "Arrivée pendant la lecture", due_at=NOW + timedelta(days=2))
        ref = approval_of(ask_loic(client, subject="Demande pendant la lecture"))
        set_expiry(client, ref, NOW + timedelta(days=2))
        return {"source": "test", "measured_at": context.measured.isoformat(), "state": "ok"}

    real = sections.SECTIONS
    monkeypatch.setattr(sections, "SECTIONS", (sections.Section("probe", "test", commit_midway),
                                               *real))
    with client.app.state.sessionmaker() as session:
        body = sections.snapshot(session, "loic", None, 14)

    assert [i["ref"] for i in body["tasks"]["items"]] == [seen]
    assert body["asks"]["items"] == []
    monkeypatch.setattr(sections, "SECTIONS", real)
    again = planning(client)
    assert len(again["tasks"]["items"]) == 2 and len(again["asks"]["items"]) == 1


@pytest.mark.parametrize(("orig", "code"), [
    (sqlite3.OperationalError("database is locked"), "db_busy"),
    (sqlite3.DatabaseError("file is not a database"), "db_error"),
])
def test_a_failing_tasks_section_leaves_the_real_asks_answering(
    client, monkeypatch, caplog, orig, code
):
    freeze(monkeypatch, NOW)
    new_task(client, "Invisible cette fois", due_at=NOW + timedelta(days=1))
    ask = approval_of(ask_loic(client, subject="Toujours visible"))
    set_expiry(client, ask, NOW + timedelta(days=1))

    def broken(context):
        context.session.execute(select(Task.id)).all()
        raise OperationalError("SELECT 1", {}, orig)

    monkeypatch.setattr(sections, "SECTIONS",
                        (replace(section_of("tasks"), read=broken), section_of("asks")))
    with caplog.at_level(logging.WARNING, logger="nexus.planning"):
        res = client.get("/api/planning")

    assert res.status_code == 200
    body = res.json()
    assert body["tasks"] == {
        "source": "nexus.db", "measured_at": NOW.isoformat(), "state": "unknown", "code": code,
        "window": WINDOW, "items": [], "total": 0, "truncated": False,
        "overdue": [], "overdue_total": 0, "overdue_truncated": False,
    }
    assert body["asks"]["state"] == "ok" and [i["ref"] for i in body["asks"]["items"]] == [ask]
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.planning"]
    assert len(lines) == 1 and lines[0].startswith(f"planning : section tasks illisible ({code}, ")
    assert "SELECT" not in lines[0] and str(orig) not in lines[0]


def test_a_failed_reopening_keeps_the_answer(client, monkeypatch, caplog):
    def broken_then_no_base(context):
        def refused(*_args, **_kwargs):
            raise OperationalError("BEGIN", {}, sqlite3.OperationalError("database is locked"))

        monkeypatch.setattr(context.session, "connection", refused)
        refused()

    def without_base(context):
        return {"source": "test", "measured_at": context.measured.isoformat(), "state": "ok"}

    monkeypatch.setattr(sections, "SECTIONS", (replace(section_of("tasks"),
                                                       read=broken_then_no_base),
                                               sections.Section("fake", "test", without_base)))
    with caplog.at_level(logging.WARNING, logger="nexus.planning"):
        res = client.get("/api/planning")

    assert res.status_code == 200
    body = res.json()
    assert body["tasks"]["state"] == "unknown" and body["fake"]["state"] == "ok"
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.planning"]
    assert lines[0].startswith("planning : section tasks illisible (db_busy, ")
    assert lines[1].startswith("planning : reprise de la lecture impossible (db_busy, ")
    assert all("BEGIN" not in line and "locked" not in line for line in lines)


def test_no_reopening_after_the_last_section(client, monkeypatch):
    def broken(context):
        def refused(*_args, **_kwargs):
            raise AssertionError("reprise inutile après la dernière section")

        monkeypatch.setattr(context.session, "connection", refused)
        raise OperationalError("SELECT 1", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(sections, "SECTIONS", (replace(section_of("asks"), read=broken),))
    res = client.get("/api/planning")
    assert res.status_code == 200 and res.json()["asks"]["state"] == "unknown"
    assert res.json()["asks"]["window"]["days"] == 14 and "overdue" not in res.json()["asks"]


def test_any_other_error_is_a_bug_and_is_not_swallowed(client, monkeypatch):
    def wrong(_context):
        raise ValueError("bogue")

    monkeypatch.setattr(sections, "SECTIONS", (replace(section_of("tasks"), read=wrong),))
    with pytest.raises(ValueError):
        client.get("/api/planning")


def _state(client):
    with client.app.state.sessionmaker() as session:
        return (session.scalar(select(func.count()).select_from(Event)),
                sorted(session.execute(select(Task.id, Task.version, Task.status))),
                sorted(session.execute(select(Approval.id, Approval.version, Approval.status))),
                live.current_cursor(session))


def test_reading_the_planning_writes_nothing(client):
    new_task(client, "En retard", due_at=now() - timedelta(hours=1))
    new_task(client, "À venir", follow_up_at=now() + timedelta(hours=1))
    set_expiry(client, approval_of(ask_loic(client, subject="Due")), now() + timedelta(days=1))
    before = _state(client)

    body = planning(client)

    assert body["tasks"]["overdue_total"] == 1 and body["tasks"]["total"] == 1
    assert body["asks"]["total"] == 1
    assert _state(client) == before


def _statements(client) -> int:
    with client.app.state.sessionmaker() as session:
        seen = []
        listener = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(session.get_bind(), "before_cursor_execute", listener)
        try:
            sections.snapshot(session, "loic", None, 14)
        finally:
            event.remove(session.get_bind(), "before_cursor_execute", listener)
    return len(seen)


def _seed(client, n: int, tag: str) -> None:
    for i in range(n):
        new_task(client, f"{tag}{i}", due_at=now() + timedelta(days=1),
                 follow_up_at=now() - timedelta(days=1))
        set_expiry(client, approval_of(ask_loic(client, subject=f"{tag}{i}")),
                   now() + timedelta(days=1))


def test_the_cost_does_not_grow_with_the_number_of_rows(client):
    _seed(client, 3, "a")
    base = _statements(client)
    _seed(client, 27, "b")
    assert _statements(client) == base
