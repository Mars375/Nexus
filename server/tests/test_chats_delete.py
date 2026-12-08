"""Deleting a native thread (plan lot 2 PR 2, N18; cases 47 to 52 and 54): one transaction, the
FTS rebuilt, the WAL checkpointed (or handed to the loop of the conversations when busy), and
the text gone from the disk."""

import logging
import sqlite3

import pytest
from chats_support import (
    chat_settings,
    db_bytes,
    detail,
    forbid_processes,
    integrity,
    marker,
    matches,
    new_thread,
    raw,
    scalar,
    seed_out,
    send,
    thread_id,
)
from sqlalchemy.exc import OperationalError

from nexus.chats import store
from nexus.conversations import retention

CONFIRM = {"confirm": True}


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def delete(client, chat, json=CONFIRM, **kwargs):
    return client.request("DELETE", f"/api/chats/{chat}", json=json, **kwargs)


def connect(settings):
    conn = sqlite3.connect(settings.db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def present(data: bytes, mark: str) -> bool:
    # FTS leaves compress the prefix a term shares with its neighbours: look for the end too.
    return mark.encode() in data or mark[-9:].encode() in data


def test_a_thread_is_deleted_with_its_messages_and_leaves_the_disk(client, settings):
    chat, kept, mark, other = new_thread(client, title="pont"), new_thread(client), marker(), \
        marker()
    assert send(client, chat, f"{mark} départ").status_code == 202
    seed_out(client, chat, "received", body=f"{mark} réponse", direction="in")
    assert send(client, kept, f"{other} reste").status_code == 202
    res = delete(client, chat)
    assert res.status_code == 204 and res.content == b""
    assert client.get(f"/api/chats/{chat}").status_code == 404
    with connect(settings) as conn:
        assert conn.execute("SELECT count(*) FROM chat_messages WHERE thread_id = :id",
                            {"id": thread_id(chat)}).fetchone()[0] == 0
        assert matches(conn, mark) == [] and len(matches(conn, other)) == 1
        integrity(conn)
    assert not present(db_bytes(settings), mark)
    assert client.get(f"/api/chats/{kept}").status_code == 200
    assert len(client.get("/api/chats/search", params={"q": other}).json()["hits"]) == 1


@pytest.mark.parametrize("json", [None, {}, {"confirm": False}, {"confirm": "true"},
                                  {"confirm": True, "x": 1}],
                         ids=["absent", "empty", "false", "text", "extra"])
def test_the_confirmation_is_required(client, json):
    chat = new_thread(client)
    assert delete(client, chat, json=json).status_code == 422
    assert client.get(f"/api/chats/{chat}").status_code == 200


@pytest.mark.parametrize("state", ["submitting", "admitted"])
def test_a_message_being_sent_keeps_the_thread(client, state):
    chat = new_thread(client)
    seed_out(client, chat, state)
    res = delete(client, chat)
    assert res.status_code == 409 and detail(res)["code"] == "reply_pending"
    assert client.get(f"/api/chats/{chat}").status_code == 200
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 1


@pytest.mark.parametrize(("state", "code"), [("queued", None), ("unknown", "reply_timeout"),
                                             ("failed", "restart_not_sent")])
def test_a_message_that_awaits_nothing_does_not(client, state, code):
    chat = new_thread(client)
    seed_out(client, chat, state, code=code)
    assert delete(client, chat).status_code == 204
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 0


def test_a_second_delete_and_an_unknown_thread_are_404(client):
    chat = new_thread(client)
    assert delete(client, chat).status_code == 204
    for ref in (chat, "nx-chat-999999", "nx-chat-0", "zq-forgé"):
        res = delete(client, ref)
        assert res.status_code == 404 and detail(res)["message"] == "discussion introuvable"
        assert "zq-forgé" not in res.text


def test_a_busy_checkpoint_is_handed_to_the_loop(client, settings, monkeypatch):
    conversations = client.app.state.conversations
    chat, mark = new_thread(client), marker()
    assert send(client, chat, f"{mark} départ").status_code == 202
    real = retention.checkpoint
    monkeypatch.setattr(retention, "checkpoint", lambda _path: False)
    assert delete(client, chat).status_code == 204
    assert conversations.checkpoint_requested.is_set()
    assert present(db_bytes(settings), mark)  # still in the WAL
    monkeypatch.setattr(retention, "checkpoint", real)
    conversations.tick()
    assert not conversations.checkpoint_requested.is_set()
    assert not present(db_bytes(settings), mark)


def test_a_request_during_a_checkpoint_waits_for_the_next_pass(client, monkeypatch):
    conversations = client.app.state.conversations
    conversations.tick()  # the first pass settles what the start left to do
    calls = []

    def during(_path):
        calls.append("checkpoint")
        conversations.request_checkpoint()  # a delete lands while this checkpoint runs
        return True

    conversations.state.checkpoint_pending = True
    monkeypatch.setattr(retention, "checkpoint", during)
    conversations.tick()
    assert calls == ["checkpoint"] and conversations.checkpoint_requested.is_set()
    monkeypatch.setattr(retention, "checkpoint", lambda _path: calls.append("next") or True)
    conversations.tick()
    assert calls == ["checkpoint", "next"]
    assert not conversations.checkpoint_requested.is_set()
    assert conversations.state.checkpoint_pending is False


def test_one_fixed_log_line(client, caplog):
    chat, mark = new_thread(client, title="titre zq-secret"), marker()
    assert send(client, chat, f"{mark} départ").status_code == 202
    raw(client, "UPDATE chat_messages SET state = 'answered'")
    assert send(client, chat, "encore").status_code == 202  # message_count: 2
    with caplog.at_level(logging.INFO, logger="nexus.chats"):
        assert delete(client, chat).status_code == 204
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
    assert lines == [f"chat : discussion {chat} supprimée par loic (2 messages)"]
    assert mark not in caplog.text and "zq-secret" not in caplog.text


def test_a_failed_rebuild_cancels_the_whole_delete(client, monkeypatch):
    chat = new_thread(client)
    send(client, chat, "pont")

    def locked(_session):
        raise OperationalError("rebuild", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(store, "_rebuild", locked)
    res = delete(client, chat)
    assert res.status_code == 503 and detail(res)["code"] == "index_busy"
    assert client.get(f"/api/chats/{chat}").status_code == 200
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 1
