"""Sending a message of the native chat (plan lot 2 PR 2, N3 to N12; cases 23, 24, 27 to 32).
The confirmation of the masking and the replay (cases 25, 26) are in `test_chats_send_confirm`."""

import logging
from dataclasses import replace
from datetime import datetime

import pytest
from chats_support import (
    HEX_KEY,
    api_key,
    chat_settings,
    db_bytes,
    detail,
    forbid_processes,
    marker,
    new_thread,
    raw,
    scalar,
    secret,
    seed_out,
    send,
    thread_id,
)

from nexus.chats.settings import ChatSettings

# Lengthened by the masking (11 → 20 characters a unit): 8 000 raw become more than 8 000.
LONG_MASKED = "password=x " * (8000 // 11)


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def messages(client) -> int:
    return scalar(client, "SELECT count(*) FROM chat_messages")


def fts(client, term: str) -> list[int]:
    with client.app.state.sessionmaker() as session:
        from sqlalchemy import text
        return [r[0] for r in session.execute(
            text("SELECT rowid FROM chat_fts WHERE chat_fts MATCH :m"), {"m": term}).all()]


def code(res) -> str:
    return detail(res)["code"]


def channel_off(client):
    client.app.state.settings = replace(client.app.state.settings, chats=ChatSettings())


def change_profile(client, chat):
    raw(client, "UPDATE chat_threads SET hermes_session_id = 's1', hermes_profile = 'autre' "
                "WHERE id = :id", id=thread_id(chat))


def fill_capacity(client, states=("queued", "submitting", "admitted", "queued")):
    for state in states:
        seed_out(client, new_thread(client), state)


def fill_rate(client, settled: int):
    chat = new_thread(client)
    for _ in range(settled):
        seed_out(client, chat, "answered")


def test_a_send_is_queued(client):
    chat, mark = new_thread(client), marker()
    text = f"pont {mark}"
    res = send(client, chat, text)
    assert res.status_code == 202, res.text
    m = res.json()
    assert (m["state"], m["direction"], m["author"], m["body"], m["redacted"], m["truncated"],
            m["state_code"], m["in_reply_to"], m["thread"], m["source"]) == (
        "queued", "out", "loic", text, False, False, None, None, chat, "nexus.db")
    assert m["cursor"].startswith("m1.")
    assert not any(name in m for name in ("client_key", "admission_id", "hermes_row_id"))
    number = int(m["id"].removeprefix("nx-chatmsg-"))
    created = scalar(client, "SELECT created_at FROM chat_messages WHERE id = :id", id=number)
    assert datetime.fromisoformat(m["at"]) == datetime.fromisoformat(created)
    thread = client.get(f"/api/chats/{chat}").json()
    assert thread["message_count"] == 1
    assert datetime.fromisoformat(thread["last_message_at"]) == datetime.fromisoformat(m["at"])
    assert fts(client, mark) == [number]
    # No worker before PR 3: the message stays queued.
    assert client.get(f"/api/chats/messages/{m['id']}").json()["state"] == "queued"


# Case 24: the canonical order (N3), one pair of neighbours per test.

def test_a_missing_thread_comes_before_an_empty_text(client):
    res = send(client, "nx-chat-999999", "")
    assert res.status_code == 404 and detail(res)["message"] == "discussion introuvable"


def test_an_empty_text_comes_before_a_refused_key(client):
    assert code(send(client, new_thread(client), " ", key=HEX_KEY)) == "text_empty"


def test_a_refused_key_comes_before_a_text_too_long_once_masked(client):
    res = send(client, new_thread(client), LONG_MASKED, key=HEX_KEY)
    assert res.status_code == 422 and code(res) == "secret_in_client_key"
    assert HEX_KEY not in res.text


def test_a_text_too_long_once_masked_is_never_offered_for_confirmation(client):
    res = send(client, new_thread(client), LONG_MASKED[:-60] + secret())
    assert res.status_code == 422 and code(res) == "text_too_long"
    assert messages(client) == 0


def test_a_replay_comes_before_the_channel(client):
    chat, key = new_thread(client), api_key()
    first = send(client, chat, "pont", key=key).json()
    channel_off(client)
    res = send(client, chat, "pont", key=key)
    assert res.status_code == 200 and res.json()["id"] == first["id"]


def test_the_channel_comes_before_the_profile(client):
    chat = new_thread(client)
    change_profile(client, chat)
    channel_off(client)
    assert code(send(client, chat)) == "channel_disabled"


def test_the_profile_comes_before_a_message_in_progress(client):
    chat = new_thread(client)
    seed_out(client, chat, "queued")
    change_profile(client, chat)
    assert code(send(client, chat)) == "profile_changed"


def test_a_message_in_progress_comes_before_the_capacity(client):
    chat = new_thread(client)
    seed_out(client, chat, "queued")
    fill_capacity(client, ("submitting", "admitted", "queued"))
    assert code(send(client, chat)) == "reply_pending"


def test_the_capacity_comes_before_the_rate(client):
    fill_capacity(client)
    fill_rate(client, 26)
    assert code(send(client, new_thread(client))) == "chat_capacity"


def test_the_rate_comes_before_the_confirmation(client):
    fill_rate(client, 30)
    res = send(client, new_thread(client), f"clé {secret()}")
    assert res.status_code == 429 and code(res) == "chat_rate_limited"
    assert "redacted_text" not in res.text


# Case 27: one message in progress per thread.

@pytest.mark.parametrize(("state", "code_", "expected"), [
    ("queued", None, "reply_pending"), ("submitting", None, "reply_pending"),
    ("admitted", None, "reply_pending"), ("unknown", "reply_timeout", "turn_unsettled"),
])
def test_a_message_in_progress_holds_the_thread(client, state, code_, expected):
    chat = new_thread(client)
    seed_out(client, chat, state, code=code_)
    res = send(client, chat)
    assert res.status_code == 409 and code(res) == expected
    assert messages(client) == 1


def test_a_second_send_waits_for_the_first(client):
    chat = new_thread(client)
    assert send(client, chat, "un").status_code == 202
    assert code(send(client, chat, "deux")) == "reply_pending"
    assert messages(client) == 1


@pytest.mark.parametrize("state", ["failed", "answered", "abandoned", "lost", "cancelled",
                                   "failed_after_submit"])
def test_a_settled_message_frees_the_thread(client, state):
    chat = new_thread(client)
    seed_out(client, chat, state)
    assert send(client, chat).status_code == 202


# Case 28: the profile is compared, never written (N11).

def test_a_thread_started_under_another_profile_is_refused(client):
    chat = new_thread(client)
    change_profile(client, chat)
    res = send(client, chat)
    assert res.status_code == 409 and code(res) == "profile_changed"
    assert messages(client) == 0


def test_the_same_profile_or_no_session_is_admitted(client):
    same = new_thread(client)
    raw(client, "UPDATE chat_threads SET hermes_session_id = 's1', hermes_profile = 'default' "
                "WHERE id = :id", id=thread_id(same))
    assert send(client, same).status_code == 202
    fresh = new_thread(client)
    assert send(client, fresh).status_code == 202
    assert scalar(client, "SELECT hermes_profile FROM chat_threads WHERE id = :id",
                  id=thread_id(fresh)) is None


# Case 29: the channel, read at each request (N12).

def test_no_send_with_the_channel_off(client):
    chat = new_thread(client)
    channel_off(client)
    res = send(client, chat)
    assert res.status_code == 409 and code(res) == "channel_disabled"
    assert messages(client) == 0


@pytest.mark.parametrize("change", ["channel = 'whatsapp'", "agent = 'mnema'"])
def test_a_thread_the_channel_does_not_serve_is_refused(client, change):
    chat = new_thread(client)
    raw(client, f"UPDATE chat_threads SET {change} WHERE id = :id", id=thread_id(chat))
    assert code(send(client, chat)) == "channel_disabled"


# Case 30: at most 4 turns in progress for the whole of Nexus.

def test_four_turns_in_progress_refuse_a_fifth(client):
    fill_capacity(client)
    res = send(client, new_thread(client))
    assert res.status_code == 409 and code(res) == "chat_capacity"
    assert messages(client) == 4


def test_unknown_turns_do_not_count(client):
    fill_capacity(client, ("unknown",) * 4)
    assert send(client, new_thread(client)).status_code == 202


# Case 31: a 422 of form never echoes the value.

@pytest.mark.parametrize("body", [
    lambda m: {"text": m, "client_key": api_key(), "extra": m},
    lambda m: {"text": 123, "client_key": api_key()},
    lambda m: {"text": m},
    lambda m: {"text": m, "client_key": m},
    lambda m: {"text": m, "client_key": api_key(), "confirm_redacted_sha256": m},
], ids=["unknown-field", "text-number", "no-key", "bad-key", "bad-print"])
def test_a_422_of_form_has_no_echo(client, body):
    mark = marker() + " ?"
    res = client.post(f"/api/chats/{new_thread(client)}/messages", json=body(mark))
    assert res.status_code == 422
    assert mark not in res.text and mark[:12] not in res.text


def test_a_lone_utf16_half_is_refused(client):
    chat = new_thread(client)
    res = client.post(f"/api/chats/{chat}/messages", headers={"Content-Type": "application/json"},
                      content='{"text": "pont \\ud800", "client_key": "' + api_key() + '"}')
    assert res.status_code == 422
    assert messages(client) == 0


# Case 32: no secret in clear anywhere.

def test_no_secret_reaches_the_disk_the_logs_or_an_answer(client, settings, caplog):
    caplog.set_level(logging.DEBUG)
    chat, key, mark = new_thread(client), api_key(), secret()
    text = f"le jeton {mark} fin"
    asked = send(client, chat, text, key=key)
    print_ = asked.json()["detail"]["redacted_sha256"]
    sent = send(client, chat, text, key=key, confirm=print_)
    assert sent.status_code == 202
    answers = [asked.text, sent.text, client.get(f"/api/chats/{chat}/messages").text,
               client.get("/api/chats/search", params={"q": "jeton"}).text]
    assert not any(mark in answer for answer in answers)
    assert mark.encode() not in db_bytes(settings)
    assert mark not in caplog.text and print_ not in caplog.text
