"""The `asks` section of the Planning (Phase 4, plan A2a P3, P5): deadlines of the asks that wait
for the reader, inside the window, still pending at the measured instant."""

from datetime import datetime, timedelta

import pytest
from inbox_support import (
    approval_of,
    ask_loic,
    forge_approval,
    publish,
    secret,
    set_expiry,
)
from planning_support import ITEM_KEYS, freeze, planning

from nexus.clock import TZ
from nexus.planning import asks as asks_module

NOW = datetime(2026, 12, 19, 10, tzinfo=TZ)


@pytest.fixture
def frozen(monkeypatch):
    return freeze(monkeypatch, NOW)


def refs(listed: list[dict]) -> list[str]:
    return [item["ref"] for item in listed]


def due_ask(client, at: datetime | None, **fields) -> str:
    ref = approval_of(ask_loic(client, **fields))
    set_expiry(client, ref, at)
    return ref


def test_an_ask_due_in_the_window_has_the_fixed_shape(client, frozen):
    at = NOW + timedelta(days=2)
    ref = due_ask(client, at, kind="needs_human", actor="helios", subject="Publier ?")

    asks = planning(client)["asks"]

    assert asks["items"] == [{"kind": "ask_due", "at": at.isoformat(), "day": "2026-12-21",
                              "ref": ref, "title": "Publier ?", "status": "pending",
                              "agent": "helios"}]
    assert set(asks["items"][0]) == ITEM_KEYS
    assert asks["total"] == 1 and asks["truncated"] is False and "overdue" not in asks


def test_a_deadline_at_the_measured_instant_is_expired_and_left_to_the_inbox(client, frozen):
    due_ask(client, NOW, subject="Pile maintenant")
    after = due_ask(client, NOW + timedelta(microseconds=1), subject="Juste après")
    assert refs(planning(client)["asks"]["items"]) == [after]


def test_no_deadline_or_outside_the_window_is_absent(client, frozen):
    due_ask(client, None, subject="Sans échéance")
    due_ask(client, NOW + timedelta(days=20), subject="Trop loin")
    inside = due_ask(client, NOW + timedelta(days=13), subject="Dedans")
    assert refs(planning(client)["asks"]["items"]) == [inside]


def test_a_window_in_the_past_shows_no_ask(client, frozen):
    due_ask(client, NOW - timedelta(hours=1), subject="Expirée hier")
    assert planning(client, **{"from": "2026-12-18", "days": 2})["asks"]["items"] == []


def test_a_decided_ask_is_absent(client, frozen):
    ref = due_ask(client, NOW + timedelta(days=1), subject="Tranchée")
    assert client.post(f"/api/approvals/{ref}/answer", json={"text": "oui"}).status_code == 200
    assert planning(client)["asks"]["items"] == []


def test_only_asks_addressed_to_the_reader_by_somebody_else(client, frozen):
    later = NOW + timedelta(days=1)
    helios_only = publish(client, "question", needs=["helios"], subject="Pour Helios")
    forged = forge_approval(client, helios_only["id"])
    set_expiry(client, forged, later)
    own = publish(client, "question", actor="loic", needs=["loic"], subject="De moi à moi")
    forged_own = forge_approval(client, own["id"])
    set_expiry(client, forged_own, later)
    both = due_ask(client, later, needs=["loic", "helios"], subject="Pour nous deux")

    assert refs(planning(client)["asks"]["items"]) == [both]


def test_a_secret_in_the_subject_is_masked(client, frozen):
    due_ask(client, NOW + timedelta(days=1), subject=f"Jeton {secret()}")
    res = client.get("/api/planning")
    assert secret() not in res.text and "[REDACTED]" in res.text


def test_old_expired_asks_are_not_even_judged(client, frozen, monkeypatch):
    for n in range(3):
        due_ask(client, NOW - timedelta(days=20), subject=f"Ancienne {n}")
    judged = []
    real = asks_module.effective_status
    monkeypatch.setattr(asks_module, "effective_status",
                        lambda approval, at: judged.append(approval.id) or real(approval, at))

    assert planning(client)["asks"]["items"] == []
    assert judged == []


def test_asks_follow_their_deadlines(client, frozen):
    late = due_ask(client, NOW + timedelta(days=3), subject="Tard")
    soon = due_ask(client, NOW + timedelta(hours=3), subject="Tôt")
    assert refs(planning(client)["asks"]["items"]) == [soon, late]
