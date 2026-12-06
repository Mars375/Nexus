"""A task born from a message outlives the message (ADR-025 D12, PR 7 T11): every purge path
sets `origin_message_id` to NULL through the foreign key and keeps the stable reference."""

import threading
from datetime import timedelta

import pytest
from conversations_api_support import (
    T0,
    enabled_settings,
    factory,
    message_ids,
    raw_sql,
    seed,
    uuid_of,
)

from nexus.conversations import retention

SESSION = uuid_of(1)
MESSAGE = uuid_of(10)
REF = f"claude-session:{SESSION}/{MESSAGE}"


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path, conv_hermes_db=tmp_path / "hermes" / "state.db")


def born_from(client, *, source="claude-code", session=SESSION, message=MESSAGE) -> str:
    [found] = message_ids(client, seed(client, source=source, session=session, ids=[message]))
    res = client.post(f"/api/conversations/messages/nx-msg-{found}/tasks",
                      json={"title": "Suivre", "objective": "Lire"})
    assert res.status_code == 201, res.text
    assert res.json()["origin_message"] == f"nx-msg-{found}"
    return res.json()["id"]


def purge(client, *, now=T0 + timedelta(days=1), retention_days=30, disabled=frozenset()):
    state = client.app.state.conversations.state
    result = retention.purge(factory(client), now=now, retention_days=retention_days,
                             disabled=disabled, state=state, stopping=threading.Event())
    assert result.complete, result.code


def unlinked(client, task_ref, ref=REF) -> None:
    task = client.get(f"/api/tasks/{task_ref}").json()
    assert task["origin_message"] is None
    assert task["origin_message_ref"] == task["origin"] == ref
    assert raw_sql(client, "SELECT count(*) FROM conversation_messages").scalar() == 0


def test_the_age_retention_unlinks_the_task(client):
    task = born_from(client)
    purge(client, now=T0 + timedelta(days=31))
    unlinked(client, task)


def test_a_session_gone_for_a_day_unlinks_the_task(client):
    task = born_from(client)
    raw_sql(client, "UPDATE conversations SET missing_since = :t", t=T0.isoformat())
    client.app.state.conversations.state.listed["claude-code"] = frozenset()
    purge(client, now=T0 + timedelta(hours=25))
    unlinked(client, task)


def test_a_disabled_source_unlinks_the_task(client):
    task = born_from(client)
    purge(client, disabled=frozenset({"claude-code"}))
    unlinked(client, task)


def test_a_replaced_hermes_base_unlinks_the_task(client):
    task = born_from(client, source="hermes", session="20261105_143022_a1b2c3", message="48213")
    result = retention.drop_source(factory(client), "hermes",
                                   client.app.state.conversations.state, threading.Event())
    assert result.complete and result.messages == 1
    unlinked(client, task, "hermes-session:20261105_143022_a1b2c3/48213")


def test_a_message_read_again_after_the_purge_is_not_linked_back(client):
    task = born_from(client)
    purge(client, disabled=frozenset({"claude-code"}))
    [again] = message_ids(client, seed(client, session=SESSION, ids=[MESSAGE]))
    body = client.get(f"/api/tasks/{task}").json()
    assert body["origin_message"] is None and body["origin_message_ref"] == REF
    place = client.get(f"/api/conversations/messages/nx-msg-{again}").json()
    assert place["external_ref"] == REF
