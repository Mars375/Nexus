"""Abandon an outgoing message in an unknown state (plan lot 2 PR 3, G19; cases C20 to C22, C24):
on Nexus's side only, the thread is free again; idempotent; any other state is a 409
`wrong_state`. A competing write is committed for real between the guarded `UPDATE` and the
read that answers."""

import logging

import pytest
from chats_support import (
    chat_settings,
    detail,
    forbid_processes,
    new_thread,
    raw,
    scalar,
    seed_out,
    send,
    thread_id,
)
from test_chats_threads import channel_off

from nexus.chats import turns
from nexus.chats.turn_rows import Conclusion, Reply

CODES = ["reply_timeout", "submit_lost", "restart_in_flight", "foreign_rows",
         "gateway_refused", "turn_lost"]
WRONG_STATE = {"code": "wrong_state",
               "message": "message : ce geste n'est pas permis dans son état actuel"}
NOT_FOUND = {"code": "not_found", "message": "message introuvable"}


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)  # nothing reaches Hermes: no process, no socket


def abandon(client, message_id, **kwargs):
    return client.post(f"/api/chats/messages/nx-chatmsg-{message_id}/abandon", **kwargs)


def state_of(client, message_id) -> tuple:
    return (scalar(client, "SELECT state FROM chat_messages WHERE id = :id", id=message_id),
            scalar(client, "SELECT state_code FROM chat_messages WHERE id = :id", id=message_id))


@pytest.mark.parametrize("code", CODES + [None])
def test_abandon_frees_the_thread(client, caplog, code):
    chat = new_thread(client)
    held = seed_out(client, chat, "unknown", code=code, admission_id="adm-1")
    assert send(client, chat, "encore").status_code == 409
    with caplog.at_level(logging.DEBUG):
        res = abandon(client, held)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    body = res.json()
    assert (body["id"], body["state"], body["state_code"]) == (
        f"nx-chatmsg-{held}", "abandoned", code)
    assert scalar(client, "SELECT settled_at FROM chat_messages WHERE id = :id",
                  id=held) is not None
    assert send(client, chat, "encore").status_code == 202
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("nexus.chats")]
    assert lines == [f"chat : message nx-chatmsg-{held} abandonné par loic"]


def test_a_second_abandon_is_the_same_answer(client, caplog):
    held = seed_out(client, new_thread(client), "unknown", code="turn_lost")
    first = abandon(client, held)
    settled = scalar(client, "SELECT settled_at FROM chat_messages WHERE id = :id", id=held)
    with caplog.at_level(logging.INFO, logger="nexus.chats"):
        again = abandon(client, held, json={"ignoré": True})
    assert again.status_code == 200
    assert {k: v for k, v in again.json().items() if k != "measured_at"} == \
        {k: v for k, v in first.json().items() if k != "measured_at"}
    assert scalar(client, "SELECT settled_at FROM chat_messages WHERE id = :id",
                  id=held) == settled
    assert not [r for r in caplog.records if r.name == "nexus.chats"]


@pytest.mark.parametrize(("state", "code"), [
    ("queued", None), ("submitting", None), ("admitted", None), ("failed", "gateway_down"),
    ("answered", None), ("failed_after_submit", "turn_failed"),
    ("cancelled", "turn_interrupted"), ("lost", None), ("received", None),
])
def test_abandon_states(client, state, code):
    direction = "in" if state == "received" else "out"
    message = seed_out(client, new_thread(client), state, code=code, direction=direction)
    res = abandon(client, message)
    assert res.status_code == 409 and detail(res) == WRONG_STATE
    assert state_of(client, message) == (state, code)


@pytest.mark.parametrize("ref", ["nx-chatmsg-0", "nx-chatmsg-999999", "nx-chatmsg-01",
                                 "nx-chat-1", "zq-forgé"])
def test_an_unknown_message_is_a_404_without_echo(client, ref):
    seed_out(client, new_thread(client), "unknown", code="reply_timeout")
    res = client.post(f"/api/chats/messages/{ref}/abandon")
    assert res.status_code == 404 and detail(res) == NOT_FOUND


def test_a_deleted_thread_is_a_404(client):
    chat = new_thread(client)
    held = seed_out(client, chat, "unknown", code="reply_timeout")
    raw(client, "DELETE FROM chat_threads WHERE id = :id", id=thread_id(chat))
    res = abandon(client, held)
    assert res.status_code == 404 and detail(res) == NOT_FOUND


def test_an_agent_is_refused_before_the_lookup(client):
    held = seed_out(client, new_thread(client), "unknown", code="reply_timeout")
    for ref in [f"nx-chatmsg-{held}", "nx-chatmsg-999999", "zq"]:
        res = client.post(f"/api/chats/messages/{ref}/abandon",
                          headers=client.headers_for("helios"))
        assert res.status_code == 403 and detail(res)["code"] == "human_only"
    assert state_of(client, held) == ("unknown", "reply_timeout")


def test_served_actions_follow_the_table_of_the_spec(client):
    chat = new_thread(client)
    held = seed_out(client, chat, "unknown", code="submit_lost")  # no admission: abandon alone
    assert client.get(f"/api/chats/{chat}").json()["pending_actions"] == ["abandon"]
    assert client.get(f"/api/chats/messages/nx-chatmsg-{held}").json()["actions"] == ["abandon"]
    read = seed_out(client, new_thread(client), "unknown", code="reply_timeout")  # PR 4b
    assert client.get(f"/api/chats/messages/nx-chatmsg-{read}").json()["actions"] == [
        "readback", "stop", "abandon"]
    lost = seed_out(client, new_thread(client), "unknown", code="turn_lost")  # PR 4c
    assert client.get(f"/api/chats/messages/nx-chatmsg-{lost}").json()["actions"] == [
        "resolve_lost", "abandon"]
    abandon(client, held)
    assert client.get(f"/api/chats/{chat}").json()["pending_actions"] == []
    other = seed_out(client, new_thread(client), "admitted")
    assert client.get(f"/api/chats/messages/nx-chatmsg-{other}").json()["actions"] == ["stop"]
    failed = seed_out(client, new_thread(client), "failed", code="gateway_down")  # PR 4a
    assert client.get(f"/api/chats/messages/nx-chatmsg-{failed}").json()["actions"] == ["retry"]


def test_abandon_with_channel_off(client):
    held = seed_out(client, new_thread(client), "unknown", code="submit_lost")
    channel_off(client)
    res = abandon(client, held)
    assert res.status_code == 200 and res.json()["state"] == "abandoned"


def test_a_readback_that_wins_first_makes_abandon_a_409(client, monkeypatch):
    held = seed_out(client, new_thread(client), "unknown", code="reply_timeout",
                    admission_id="adm-1")
    real = turns.abandon

    def readback_commits_first(session, message_id):
        done = Conclusion("answered", None, 10, (Reply(11, "OK", False, False),))
        with client.app.state.sessionmaker() as other:
            assert turns.settle(other, message_id, "unknown", "adm-1", done,
                                current="reply_timeout") == "answered"
        return real(session, message_id)

    monkeypatch.setattr(turns, "abandon", readback_commits_first)
    res = abandon(client, held)
    assert res.status_code == 409 and detail(res) == WRONG_STATE
    assert state_of(client, held) == ("answered", None)


def test_a_deletion_that_wins_first_makes_abandon_a_404(client, monkeypatch):
    chat = new_thread(client)
    held = seed_out(client, chat, "unknown", code="reply_timeout")
    real = turns.abandon

    def deletion_commits_first(session, message_id):
        raw(client, "DELETE FROM chat_threads WHERE id = :id", id=thread_id(chat))
        return real(session, message_id)

    monkeypatch.setattr(turns, "abandon", deletion_commits_first)
    res = abandon(client, held)
    assert res.status_code == 404 and detail(res) == NOT_FOUND
