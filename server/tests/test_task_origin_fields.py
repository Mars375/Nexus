"""Provenance of a task born from a message (ADR-025 D12, PR 7 T5, T10): the two fields are
never written through the task routes, and every actor reads them."""

import pytest
from conversations_api_support import enabled_settings, message_ids, raw_sql, seed

from nexus.tasks import service
from nexus.tasks.rules import RuleViolation

REF = "claude-session:0b6c7f1e-2a4d-4c3b-9e8f-1a2b3c4d5e6f/1c6c7f1e-2a4d-4c3b-9e8f-1a2b3c4d5e6f"


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path)


def a_task(client) -> str:
    res = client.post("/api/tasks", json={"title": "Pont", "objective": "Lire"})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def linked_task(client) -> tuple[str, int]:
    """A task linked to a message, written in SQL until the route exists."""
    ref = a_task(client)
    [message] = message_ids(client, seed(client))
    raw_sql(client, "UPDATE tasks SET origin = :r, origin_message_ref = :r, "
            "origin_message_id = :m WHERE id = :t",
            r=REF, m=message, t=int(ref.removeprefix("nx-task-")))
    return ref, message


@pytest.mark.parametrize("field", ["origin_message_ref", "origin_message_id", "origin_message"])
def test_create_refuses_the_provenance_fields(client, field):
    res = client.post("/api/tasks", json={"title": "Pont", "objective": "Lire", field: REF})
    assert res.status_code == 422
    assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("field", ["origin_message_ref", "origin_message_id", "origin_message"])
def test_patch_refuses_the_provenance_fields(client, field):
    ref, _ = linked_task(client)
    res = client.patch(f"/api/tasks/{ref}", json={field: "claude-session:x/y"})
    assert res.status_code == 422
    assert client.get(f"/api/tasks/{ref}").json()["origin_message_ref"] == REF


def test_the_service_refuses_the_reference_as_not_updatable(client):
    ref, _ = linked_task(client)
    with client.app.state.sessionmaker() as session:
        task = service.get_task(session, int(ref.removeprefix("nx-task-")))
        for field in ("origin_message_ref", "origin_message_id"):
            with pytest.raises(RuleViolation) as refused:
                service.update_task(session, task, {field: None}, "loic")
            assert refused.value.code == "not_updatable"


def test_patching_origin_leaves_the_provenance(client):
    ref, message = linked_task(client)
    res = client.patch(f"/api/tasks/{ref}", json={"origin": "note de Loïc"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["origin"] == "note de Loïc"
    assert body["origin_message_ref"] == REF and body["origin_message"] == f"nx-msg-{message}"


@pytest.mark.parametrize("actor", ["loic", "codex", "helios"])
def test_every_actor_reads_the_provenance_without_an_index_handle(client, actor):
    ref, message = linked_task(client)
    res = client.get(f"/api/tasks/{ref}", headers=client.headers_for(actor))
    assert res.status_code == 200
    body = res.json()
    assert body["origin_message_ref"] == REF and body["origin_message"] == f"nx-msg-{message}"
    assert "nx-conv" not in res.text
    [listed] = client.get("/api/tasks", headers=client.headers_for(actor)).json()
    assert listed["origin_message"] == f"nx-msg-{message}"


def test_a_task_without_provenance_reads_null(client):
    body = client.get(f"/api/tasks/{a_task(client)}").json()
    assert body["origin_message_ref"] is None and body["origin_message"] is None
