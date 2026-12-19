"""The `tasks` section of the Planning (Phase 4, plan A2a P3, P4, P6): due dates and follow-ups of
open tasks in the window, everything past in `overdue` without a lower bound, a fixed item shape,
the cut."""

from datetime import datetime, timedelta

import pytest
from planning_support import ITEM_KEYS, freeze, kinds_refs, new_task, planning, set_task

from nexus.clock import TZ
from nexus.planning import items as planning_items

NOW = datetime(2026, 12, 19, 10, tzinfo=TZ)


@pytest.fixture
def frozen(monkeypatch):
    return freeze(monkeypatch, NOW)


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_a_finished_task_is_neither_overdue_nor_in_the_window(client, frozen, status):
    past = new_task(client, "Passée", due_at=NOW - timedelta(days=2),
                    follow_up_at=NOW - timedelta(days=1))
    coming = new_task(client, "À venir", due_at=NOW + timedelta(days=2),
                      follow_up_at=NOW + timedelta(days=3))
    set_task(client, past, status=status)
    set_task(client, coming, status=status)

    tasks = planning(client)["tasks"]

    assert tasks["items"] == [] and tasks["overdue"] == []
    assert tasks["total"] == 0 and tasks["overdue_total"] == 0


def test_a_follow_up_set_by_patch_on_a_todo_task_is_listed_with_its_status(client, frozen):
    ref = new_task(client, "Relance libre")
    at = NOW + timedelta(days=1)
    res = client.patch(f"/api/tasks/{ref}", json={"follow_up_at": at.isoformat()})
    assert res.status_code == 200, res.text

    [item] = planning(client)["tasks"]["items"]

    assert item == {"kind": "follow_up", "at": at.isoformat(), "day": "2026-12-20", "ref": ref,
                    "title": "Relance libre", "status": "todo", "agent": None}


def test_a_blocked_task_keeps_its_status_so_its_follow_up_stands_out(client, frozen):
    ref = new_task(client, "Bloquée", lead_agent="helios")
    set_task(client, ref, status="blocked", follow_up_at=NOW + timedelta(hours=2))

    [item] = planning(client)["tasks"]["items"]

    assert (item["kind"], item["status"], item["agent"]) == ("follow_up", "blocked", "helios")


def test_overdue_is_strictly_before_the_measured_instant(client, frozen):
    hour = new_task(client, "Passée d'une heure", due_at=NOW - timedelta(hours=1))
    tick = new_task(client, "Passée d'une microseconde", due_at=NOW - timedelta(microseconds=1))
    exact = new_task(client, "Pile maintenant", due_at=NOW)

    tasks = planning(client)["tasks"]

    assert kinds_refs(tasks["overdue"]) == [("due", hour), ("due", tick)]
    assert kinds_refs(tasks["items"]) == [("due", exact)]
    assert tasks["overdue_total"] == 2 and tasks["total"] == 1


def test_overdue_has_no_lower_bound_and_ignores_the_window(client, frozen):
    old = new_task(client, "Très ancienne", follow_up_at=NOW - timedelta(days=400))

    tasks = planning(client, **{"from": "2027-02-01", "days": 1})["tasks"]

    assert kinds_refs(tasks["overdue"]) == [("follow_up", old)]
    assert tasks["overdue"][0]["day"] == "2025-11-14"


def test_a_task_with_both_dates_gives_two_items(client, frozen):
    ref = new_task(client, "Deux dates", due_at=NOW + timedelta(days=3),
                   follow_up_at=NOW + timedelta(days=1))
    assert kinds_refs(planning(client)["tasks"]["items"]) == [("follow_up", ref), ("due", ref)]


def test_items_follow_instants_not_text(client, monkeypatch):
    freeze(monkeypatch, datetime(2026, 10, 1, tzinfo=TZ))
    # In the repeated hour of 2026-10-25, 02:15+01:00 comes after 02:30+02:00.
    after = new_task(client, "Après", due_at=datetime.fromisoformat("2026-10-25T02:15:00+01:00"))
    before = new_task(client, "Avant", due_at=datetime.fromisoformat("2026-10-25T02:30:00+02:00"))
    rounded = new_task(client, "Ronde", due_at=datetime.fromisoformat("2026-10-25T03:00:00+01:00"))
    micro = new_task(client, "Micro",
                     due_at=datetime.fromisoformat("2026-10-25T02:59:59.999999+01:00"))
    same = new_task(client, "Même instant",
                    follow_up_at=datetime.fromisoformat("2026-10-25T03:00:00+01:00"))

    items = planning(client, **{"from": "2026-10-25", "days": 1})["tasks"]["items"]

    assert kinds_refs(items) == [("due", before), ("due", after), ("due", micro),
                                 ("due", rounded), ("follow_up", same)]


def test_an_item_has_a_fixed_shape_and_nothing_else(client, frozen):
    new_task(client, "Forme", due_at=NOW + timedelta(days=1), lead_agent="codex",
             next_action="Prochaine action privée", expected_evidence="Une preuve")

    [item] = planning(client)["tasks"]["items"]

    assert set(item) == ITEM_KEYS
    assert item["agent"] == "codex" and item["status"] == "todo"
    assert "Livrer" not in str(item) and "privée" not in str(item)


def test_the_cut_applies_to_items_and_overdue_separately(client, frozen, monkeypatch):
    monkeypatch.setattr(planning_items, "LIMIT", 2)
    coming = [new_task(client, f"À venir {n}", due_at=NOW + timedelta(hours=n + 1))
              for n in range(3)]
    late = [new_task(client, f"En retard {n}", due_at=NOW - timedelta(hours=3 - n))
            for n in range(2)]

    tasks = planning(client)["tasks"]

    assert kinds_refs(tasks["items"]) == [("due", coming[0]), ("due", coming[1])]
    assert tasks["total"] == 3 and tasks["truncated"] is True
    assert kinds_refs(tasks["overdue"]) == [("due", late[0]), ("due", late[1])]
    assert tasks["overdue_total"] == 2 and tasks["overdue_truncated"] is False


def test_the_default_cut_is_500(client, frozen):
    assert planning_items.LIMIT == 500
    assert planning(client)["tasks"]["truncated"] is False
