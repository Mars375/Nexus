"""`POST /api/conversations/messages/{msg_ref}/tasks` (ADR-025 D12, PR 7 T4 to T8): a task born
from a message, with its stable reference and nothing of the message's text."""

import sqlite3
import uuid

import pytest
from conversations_api_support import (
    detail,
    enabled_settings,
    message_ids,
    raw_sql,
    seed,
    uuid_of,
    without_roots,
)
from sqlalchemy.exc import IntegrityError, OperationalError

from nexus import actors, live
from nexus.conversations import queries
from nexus.tasks import api as tasks_api
from nexus.tasks import service

NOT_FOUND = {"code": "not_found", "message": "message introuvable"}
BODY = {"title": "Relancer le correctif", "objective": "Le correctif est fusionné"}
SESSION = uuid_of(1)


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path, conv_hermes_db=tmp_path / "hermes" / "state.db")


def post(client, msg_ref, json=BODY, **kwargs):
    return client.post(f"/api/conversations/messages/{msg_ref}/tasks", json=json, **kwargs)


def a_message(client, *, source="claude-code", session=SESSION, message=None, **kwargs) -> int:
    message = message if message is not None else uuid_of(10)
    [found] = message_ids(client, seed(client, source=source, session=session, ids=[message],
                                       **kwargs))
    return found


def tasks(client) -> list[dict]:
    return client.get("/api/tasks").json()


def history(client, task_ref) -> list[dict]:
    return client.get(f"/api/tasks/{task_ref}/history").json()


@pytest.mark.parametrize(("source", "session", "message", "expected"), [
    ("claude-code", SESSION, uuid_of(10), f"claude-session:{SESSION}/{uuid_of(10)}"),
    ("codex", SESSION, "0", f"codex-session:{SESSION}/0"),
    ("hermes", "20261105_143022_a1b2c3", "48213",
     "hermes-session:20261105_143022_a1b2c3/48213"),
])
def test_loic_creates_a_task_from_a_message(client, source, session, message, expected):
    found = a_message(client, source=source, session=session, message=message)
    res = post(client, f"nx-msg-{found}", json=BODY | {"next_action": "relire",
                                                        "priority": "high"})
    assert res.status_code == 201, res.text
    assert res.headers["cache-control"] == "no-store"
    task = res.json()
    assert task["status"] == "backlog" and task["lead_agent"] is None
    assert task["origin"] == task["origin_message_ref"] == expected
    assert task["origin_message"] == f"nx-msg-{found}"
    assert task["created_by"] == "loic" and task["priority"] == "high"
    assert task["next_action"] == "relire"
    assert task["source"] == "nexus.db" and task["measured_at"]
    assert client.get(f"/api/tasks/{task['id']}").json()["origin_message_ref"] == expected


def test_nothing_of_the_message_is_copied(client):
    mark = "zq" + uuid.uuid4().hex[:10]
    found = a_message(client, bodies=[f"corps {mark}"], title=f"titre {mark}",
                      workspace=f"F:\\Projet\\{mark}")
    task = post(client, f"nx-msg-{found}").json()
    assert mark not in client.get(f"/api/tasks/{task['id']}").text
    assert mark not in client.get(f"/api/tasks/{task['id']}/history").text
    [created] = history(client, task["id"])
    assert created["action"] == "created"
    assert created["changes"]["origin_message_ref"] == [None, task["origin_message_ref"]]


@pytest.mark.parametrize("extra", [
    {"status": "todo"}, {"lead_agent": "codex"}, {"origin": "x"},
    {"origin_message_ref": "claude-session:x/y"}, {"origin_message_id": 1}, {"context": []},
    {"priority": "urgent"}, {"title": "   "}, {"objective": ""}, {"next_action": 3},
])
def test_an_invalid_body_is_422_and_writes_nothing(client, extra):
    found = a_message(client)
    res = post(client, f"nx-msg-{found}", json=BODY | extra)
    assert res.status_code == 422
    assert tasks(client) == []


@pytest.mark.parametrize("missing", ["title", "objective"])
def test_a_missing_field_is_422(client, missing):
    found = a_message(client)
    body = {k: v for k, v in BODY.items() if k != missing}
    assert post(client, f"nx-msg-{found}", json=body).status_code == 422
    assert tasks(client) == []


@pytest.mark.parametrize(("field", "code"), [("title", "title_required"),
                                             ("objective", "objective_required")])
def test_a_field_reduced_to_a_secret_is_409(client, field, code):
    found = a_message(client)
    res = post(client, f"nx-msg-{found}", json=BODY | {field: "ghp_" + "A" * 36})
    assert res.status_code == 409 and detail(res)["code"] == code
    assert tasks(client) == []


def test_a_secret_in_the_title_is_masked(client):
    found = a_message(client)
    secret = "ghp_" + "A" * 36
    res = post(client, f"nx-msg-{found}", json=BODY | {"title": f"Voir {secret}"})
    assert res.status_code == 201
    assert secret not in res.text
    assert any(h["action"] == "secret_redacted" for h in history(client, res.json()["id"]))


@pytest.mark.parametrize("msg_ref", ["nx-msg-x", "nx-msg-" + "1" * 13, "nx-msg-²",
                                     "nx-msg-999999", "NX-MSG-1"])
def test_a_wrong_or_absent_handle_is_the_same_404(client, msg_ref):
    a_message(client)
    res = post(client, msg_ref)
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    assert msg_ref not in res.text
    assert tasks(client) == []


def test_a_purged_message_or_a_hidden_source_is_the_same_404(client):
    found = a_message(client)
    other = a_message(client, session=uuid_of(2), message=uuid_of(20))
    raw_sql(client, "DELETE FROM conversation_messages WHERE id = :m", m=found)
    res = post(client, f"nx-msg-{found}")
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    without_roots(client)
    res = post(client, f"nx-msg-{other}")
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    assert tasks(client) == []


def test_a_message_without_a_stable_reference_is_409(client):
    [found] = message_ids(client, seed(client, session="s1"))
    res = post(client, f"nx-msg-{found}")
    assert res.status_code == 409 and detail(res) == {
        "code": "message_ref_invalid",
        "message": "ce message n'a pas de référence stable : tâche non créée"}
    assert tasks(client) == []


def test_two_sends_give_two_tasks(client):
    found = a_message(client)
    first, second = (post(client, f"nx-msg-{found}").json() for _ in range(2))
    assert first["id"] != second["id"]
    assert first["origin_message"] == second["origin_message"] == f"nx-msg-{found}"
    assert len(tasks(client)) == 2


def test_a_message_purged_between_read_and_write_is_404(client, monkeypatch):
    found = a_message(client)
    real = queries.locate_message

    def purged_meanwhile(session, message_id, visible):
        located = real(session, message_id, visible)
        raw_sql(client, "DELETE FROM conversation_messages WHERE id = :m", m=message_id)
        return located

    monkeypatch.setattr(queries, "locate_message", purged_meanwhile)
    res = post(client, f"nx-msg-{found}")
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    assert tasks(client) == []
    assert raw_sql(client, "SELECT count(*) FROM task_history").scalar() == 0


def test_another_integrity_error_is_not_a_404(client, monkeypatch):
    found = a_message(client)

    def broken(*_args, **_kwargs):
        raise IntegrityError("INSERT", {}, sqlite3.IntegrityError("UNIQUE constraint failed"))

    monkeypatch.setattr(service, "create_task", broken)
    res = post(client, f"nx-msg-{found}")
    assert res.status_code == 500 and detail(res)["code"] == "index_error"


def test_a_busy_database_is_503(client, monkeypatch):
    found = a_message(client)

    def busy(_session):
        raise OperationalError("COMMIT", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(tasks_api, "commit", busy)
    res = post(client, f"nx-msg-{found}")
    assert res.status_code == 503 and detail(res)["code"] == "index_busy"
    assert res.headers["retry-after"] == "1"
    assert tasks(client) == []


@pytest.mark.parametrize("agent", sorted(actors.AGENTS))
def test_an_agent_is_refused_before_any_read(client, monkeypatch, agent):
    found = a_message(client)

    def boom(*_args, **_kwargs):
        raise AssertionError("lecture atteinte")

    monkeypatch.setattr(queries, "locate_message", boom)
    headers = client.headers_for(agent)
    for msg_ref, body in ((f"nx-msg-{found}", {}), (f"nx-msg-{found}", BODY | {"x": 1}),
                          ("nx-msg-999999", BODY)):
        res = post(client, msg_ref, json=body, headers=headers)
        assert res.status_code == 403 and detail(res)["code"] == "human_only"
    assert tasks(client) == []


@pytest.mark.parametrize("actor", ["loic", "helios"])
def test_a_malformed_json_body_is_422_before_anything(client, monkeypatch, actor):
    found = a_message(client)

    def boom(*_args, **_kwargs):
        raise AssertionError("lecture atteinte")

    monkeypatch.setattr(queries, "locate_message", boom)
    res = client.post(f"/api/conversations/messages/nx-msg-{found}/tasks",
                      content=b'{"title": "zqmalforme', headers={
                          **client.headers_for(actor), "Content-Type": "application/json"})
    assert res.status_code == 422 and res.json()["detail"][0]["type"] == "json_invalid"
    assert "zqmalforme" not in res.text


def test_without_a_token_or_with_a_revoked_one_is_401(client, anonymous):
    found = a_message(client)
    res = post(anonymous, f"nx-msg-{found}")
    assert res.status_code == 401 and detail(res)["code"] == "auth_required"
    headers = client.headers_for("loic")
    raw_sql(client, "UPDATE actor_tokens SET revoked_at = '2026-11-27T12:00:00+00:00'")
    res = post(client, f"nx-msg-{found}", headers=headers)
    assert res.status_code == 401 and detail(res)["code"] == "invalid_token"


def test_the_websocket_carries_only_the_task_change(client):
    found = a_message(client, bodies=["zqdirect"])
    with client.app.state.sessionmaker() as session:
        cursor = live.current_cursor(session)
    task = post(client, f"nx-msg-{found}").json()
    with client.app.state.sessionmaker() as session:
        changes, _ = live.changes_since(session, cursor)
    assert [{k: v for k, v in c.items() if k != "cursor"} for c in changes] == [
        {"type": "task_changed", "task": task["id"]}]
    assert "zqdirect" not in str(changes)
