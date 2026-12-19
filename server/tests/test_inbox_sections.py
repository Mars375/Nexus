"""The Inbox as a set of sections (Phase 4, plan A1a cases 14 to 19): the empty state, one
instant for every section, a section that fails without stopping the others, a read that writes
nothing, a constant cost."""

import logging
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from inbox_support import approval_of, ask_loic, detail, freeze, inbox, set_expiry
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from nexus import live
from nexus.approvals import service as approvals
from nexus.clock import TZ, now
from nexus.inbox import asks as asks_module
from nexus.inbox import sections
from nexus.models import Approval, Event


def subjects(listed: list[dict]) -> list[str]:
    return [a["subject"] for a in listed]


def healthy(context) -> dict:
    return {"source": "test", "measured_at": context.measured.isoformat(), "state": "ok",
            "code": None, "items": [{"n": 1}], "total": 1, "truncated": False}


def test_an_empty_base_is_an_honest_ok(client, monkeypatch):
    instant = freeze(monkeypatch, datetime(2026, 12, 19, 10, tzinfo=TZ))

    body = inbox(client)

    assert list(body) == ["asks"]
    asks = body["asks"]
    assert asks == {
        "source": "nexus.db", "measured_at": asks["measured_at"], "state": "ok", "code": None,
        "items": [], "total": 0, "truncated": False,
        "expired": [], "expired_total": 0, "expired_truncated": False,
    }
    measured = datetime.fromisoformat(asks["measured_at"])
    assert measured.tzinfo is not None and measured == instant


def test_every_section_reads_the_same_instant(client, monkeypatch):
    decided = ask_loic(client, subject="Tranchée pendant la lecture")

    def commit_midway(context):
        # SQLite fixes the snapshot at the first SELECT of the transaction, not at BEGIN.
        context.session.execute(select(Event.id)).all()
        ask_loic(client, subject="Arrivée pendant la lecture")
        with client.app.state.sessionmaker() as other:
            approvals.answer(other, approval_of(decided), "loic", "A")
            other.commit()
        return healthy(context)

    real = sections.SECTIONS
    monkeypatch.setattr(sections, "SECTIONS", (sections.Section("probe", "test", commit_midway),
                                               *real))
    with client.app.state.sessionmaker() as session:
        body = sections.snapshot(session, "loic", 200)

    assert body["probe"]["state"] == "ok"
    assert [(a["subject"], a["approval"]["status"]) for a in body["asks"]["items"]] == [
        ("Tranchée pendant la lecture", "pending")]
    monkeypatch.setattr(sections, "SECTIONS", real)
    assert subjects(inbox(client)["asks"]["items"]) == ["Arrivée pendant la lecture"]


def test_an_ask_decided_between_the_list_and_the_gesture(client):
    ref = approval_of(ask_loic(client, subject="Déjà vue"))
    assert [a["approval"]["ref"] for a in inbox(client)["asks"]["items"]] == [ref]

    assert client.post(f"/api/approvals/{ref}/answer", json={"text": "A"}).status_code == 200
    res = client.post(f"/api/approvals/{ref}/answer", json={"text": "B"})
    assert res.status_code == 409 and detail(res)["code"] == "approval_already_decided"
    assert client.post(f"/api/approvals/{ref}/answer", json={"text": "A"}).status_code == 200
    assert inbox(client)["asks"]["items"] == []


@pytest.mark.parametrize(("orig", "code"), [
    (sqlite3.OperationalError("database is locked"), "db_busy"),
    (sqlite3.DatabaseError("file is not a database"), "db_error"),
])
def test_a_failing_section_is_unknown_and_the_others_still_answer(
    client, monkeypatch, caplog, orig, code
):
    ask_loic(client, subject="Invisible cette fois")

    def broken(_context):
        raise OperationalError("SELECT 1", {}, orig)

    asks = replace(sections.SECTIONS[0], read=broken)
    monkeypatch.setattr(sections, "SECTIONS", (asks, sections.Section("fake", "test", healthy)))
    with caplog.at_level(logging.WARNING, logger="nexus.inbox"):
        res = client.get("/api/inbox")

    assert res.status_code == 200
    body = res.json()
    assert body["asks"] == {
        "source": "nexus.db", "measured_at": body["asks"]["measured_at"], "state": "unknown",
        "code": code, "items": [], "total": 0, "truncated": False,
        "expired": [], "expired_total": 0, "expired_truncated": False,
    }
    assert datetime.fromisoformat(body["asks"]["measured_at"]).tzinfo is not None
    assert body["fake"]["state"] == "ok" and body["fake"]["items"] == [{"n": 1}]
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.inbox"]
    assert len(lines) == 1 and lines[0].startswith(f"inbox : section asks illisible ({code}, ")
    assert "SELECT" not in lines[0] and str(orig) not in lines[0]


def test_a_failed_reopening_keeps_the_answer_and_the_sections_without_the_base(
    client, monkeypatch, caplog
):
    def broken_then_no_base(context):
        def refused(*_args, **_kwargs):
            raise OperationalError("BEGIN", {}, sqlite3.OperationalError("database is locked"))

        # The reopening after this failure fails too: no connection is handed out any more.
        monkeypatch.setattr(context.session, "connection", refused)
        refused()

    asks = replace(sections.SECTIONS[0], read=broken_then_no_base)
    monkeypatch.setattr(sections, "SECTIONS", (asks, sections.Section("fake", "test", healthy)))
    with caplog.at_level(logging.WARNING, logger="nexus.inbox"):
        res = client.get("/api/inbox")

    assert res.status_code == 200
    body = res.json()
    assert body["asks"]["state"] == "unknown" and body["asks"]["code"] == "db_busy"
    assert body["fake"]["state"] == "ok" and body["fake"]["items"] == [{"n": 1}]
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.inbox"]
    assert lines[0].startswith("inbox : section asks illisible (db_busy, ")
    assert lines[1].startswith("inbox : reprise de la lecture impossible (db_busy, ")
    assert all("BEGIN" not in line and "locked" not in line for line in lines)


def test_no_reopening_after_the_last_section(client, monkeypatch):
    def broken(context):
        def refused(*_args, **_kwargs):
            raise AssertionError("reprise inutile après la dernière section")

        monkeypatch.setattr(context.session, "connection", refused)
        raise OperationalError("SELECT 1", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(sections, "SECTIONS", (replace(sections.SECTIONS[0], read=broken),))
    res = client.get("/api/inbox")
    assert res.status_code == 200 and res.json()["asks"]["state"] == "unknown"


def test_any_other_error_is_a_bug_and_is_not_swallowed(client, monkeypatch):
    def wrong(_context):
        raise ValueError("bogue")

    monkeypatch.setattr(sections, "SECTIONS", (replace(sections.SECTIONS[0], read=wrong),))
    with pytest.raises(ValueError):
        client.get("/api/inbox")


def _state(client):
    with client.app.state.sessionmaker() as session:
        return (session.scalar(select(func.count()).select_from(Event)),
                sorted(session.execute(select(Approval.id, Approval.version, Approval.status))),
                live.current_cursor(session))


def test_reading_the_inbox_writes_nothing(client):
    ask_loic(client, subject="En attente")
    expired = ask_loic(client, subject="Expirée")
    set_expiry(client, approval_of(expired), now() - timedelta(hours=1))
    before = _state(client)

    body = inbox(client)

    assert body["asks"]["total"] == 1 and body["asks"]["expired_total"] == 1
    assert _state(client) == before


def _statements(client) -> int:
    with client.app.state.sessionmaker() as session:
        seen = []
        listener = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(session.get_bind(), "before_cursor_execute", listener)
        try:
            sections.snapshot(session, "loic", 200)
        finally:
            event.remove(session.get_bind(), "before_cursor_execute", listener)
    return len(seen)


def test_the_cost_does_not_grow_with_the_number_of_asks(client):
    for n in range(3):
        ask_loic(client, subject=f"a{n}")
    base = _statements(client)
    for n in range(27):
        ask_loic(client, subject=f"b{n}")
    assert _statements(client) == base


def test_old_expired_approvals_are_not_even_read(client, monkeypatch):
    for n in range(4):
        old = ask_loic(client, subject=f"Ancienne {n}")
        set_expiry(client, approval_of(old), now() - timedelta(days=20))
    judged = []
    real = asks_module.effective_status
    monkeypatch.setattr(asks_module, "effective_status",
                        lambda approval, at: judged.append(approval.id) or real(approval, at))

    asks = inbox(client)["asks"]

    assert asks["items"] == [] and asks["expired"] == []
    assert judged == []  # the window is applied in SQL: they were never read
