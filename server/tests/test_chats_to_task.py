"""A task born from a native message (plan lot 2 PR 2, N19; cases 53 and 55 to 60): the stable
reference `nx-chatmsg-<n>`, nothing of the message copied."""

from dataclasses import replace

import pytest
from chats_support import (
    chat_settings,
    detail,
    forbid_processes,
    marker,
    new_thread,
    raw,
    seed_out,
    send,
)

from nexus.chats.settings import ChatSettings
from nexus.conversations import to_task

TASK = {"title": "Relancer le correctif", "objective": "Le correctif est fusionné"}
NOT_FOUND = {"code": "not_found", "message": "message introuvable"}


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def post(client, ref, json=TASK, **kwargs):
    return client.post(f"/api/chats/messages/{ref}/tasks", json=json, **kwargs)


def tasks(client) -> list[dict]:
    return client.get("/api/tasks").json()


def a_message(client, kind: str, body: str = "pont levis") -> str:
    chat = new_thread(client)
    if kind == "queued":
        res = send(client, chat, body)
        assert res.status_code == 202
        return res.json()["id"]
    if kind == "failed":
        return f"nx-chatmsg-{seed_out(client, chat, 'failed', body=body, code='gateway_down')}"
    return f"nx-chatmsg-{seed_out(client, chat, 'received', body=body, direction='in')}"


@pytest.mark.parametrize("kind", ["queued", "failed", "incoming"])
def test_loic_creates_a_task_from_a_native_message(client, kind):
    ref = a_message(client, kind)
    res = post(client, ref, json=TASK | {"next_action": "relire", "priority": "high"})
    assert res.status_code == 201, res.text
    task = res.json()
    assert task["origin"] == task["origin_message_ref"] == ref
    assert task["origin_message"] is None
    assert (task["status"], task["lead_agent"], task["human_owner"], task["created_by"],
            task["priority"], task["next_action"]) == ("backlog", None, "loic", "loic", "high",
                                                       "relire")


def test_nothing_of_the_message_is_copied(client):
    mark = marker()
    ref = a_message(client, "incoming", body=f"{mark} à reprendre")
    task = post(client, ref).json()
    history = client.get(f"/api/tasks/{task['id']}/history").json()
    assert mark not in str(task) and mark not in str(history)


@pytest.mark.parametrize("ref", ["nx-chatmsg-999999", "nx-msg-1", "nx-chatmsg-0", "zq-forgé"])
def test_an_unknown_message_is_a_404(client, ref):
    a_message(client, "incoming")
    res = post(client, ref)
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    assert tasks(client) == []


def test_a_message_of_a_deleted_thread_is_a_404(client):
    ref = a_message(client, "incoming")
    raw(client, "DELETE FROM chat_threads")
    assert post(client, ref).status_code == 404 and tasks(client) == []


def test_a_thread_deleted_while_the_task_is_written_leaves_no_task(client, monkeypatch):
    ref = a_message(client, "incoming")
    real = to_task.service.create_task

    def after_a_delete(*args, **kwargs):
        raw(client, "DELETE FROM chat_threads")  # committed by another connection
        return real(*args, **kwargs)

    monkeypatch.setattr(to_task.service, "create_task", after_a_delete)
    res = post(client, ref)
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    monkeypatch.undo()
    assert tasks(client) == []


@pytest.mark.parametrize("body", [TASK | {"x": 1}, TASK | {"title": "   "},
                                  TASK | {"lead_agent": "helios"}, {"title": "Seul"}],
                         ids=["extra", "blank-title", "agent", "no-objective"])
def test_a_bad_body_is_a_422(client, body):
    ref = a_message(client, "incoming")
    assert post(client, ref, json=body).status_code == 422
    res = post(client, ref, json=body, headers=client.headers_for("helios"))
    assert res.status_code == 403 and detail(res)["code"] == "human_only"


def test_the_channel_off_still_creates_the_task(client):
    ref = a_message(client, "incoming")
    client.app.state.settings = replace(client.app.state.settings, chats=ChatSettings())
    assert post(client, ref).status_code == 201


def test_the_route_of_the_lot_1_refuses_the_native_shape(client):
    ref = a_message(client, "incoming")
    res = client.post(f"/api/conversations/messages/{ref}/tasks", json=TASK)
    assert res.status_code == 404 and tasks(client) == []


def test_a_task_keeps_its_reference_after_the_thread_is_deleted(client):
    ref = a_message(client, "queued")
    task = post(client, ref).json()
    chat = client.get(f"/api/chats/messages/{ref}").json()["thread"]
    res = client.request("DELETE", f"/api/chats/{chat}", json={"confirm": True})
    assert res.status_code == 204
    after = client.get(f"/api/tasks/{task['id']}").json()
    assert after["origin_message_ref"] == after["origin"] == ref
    res = client.get(f"/api/chats/messages/{ref}")
    assert res.status_code == 404 and detail(res) == NOT_FOUND
