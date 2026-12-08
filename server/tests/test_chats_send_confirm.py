"""The confirmation of the masking and the replay of a send (plan lot 2 PR 2, N6, N7; cases 25
and 26)."""

import hashlib

import pytest
from chats_support import (
    api_key,
    chat_settings,
    detail,
    forbid_processes,
    marker,
    new_thread,
    raw,
    scalar,
    secret,
    send,
)

from nexus import secrets


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def written(client) -> tuple[int, int]:
    return (scalar(client, "SELECT count(*) FROM chat_messages"),
            scalar(client, "SELECT count(*) FROM chat_fts WHERE chat_fts MATCH 'REDACTED'"))


def asked(res, text: str) -> dict:
    assert res.status_code == 409, res.text
    body = detail(res)
    assert body["code"] == "redaction_confirm_required"
    assert body["redacted_text"] == secrets.redact(text)[0]
    assert body["redacted_sha256"] == sha(body["redacted_text"])
    assert res.headers["cache-control"] == "no-store"
    return body


@pytest.mark.parametrize("length", [None, 8000], ids=["short", "8000"])
def test_a_masked_text_is_confirmed_then_sent(client, length):
    chat, key = new_thread(client), api_key()
    tail = f" {secret()} fin"
    text = "clé" + tail if length is None else "a" * (length - len(tail)) + tail
    assert len(text) <= 8000
    body = asked(send(client, chat, text, key=key), text)
    assert written(client) == (0, 0)
    res = send(client, chat, text, key=key, confirm=body["redacted_sha256"])
    assert res.status_code == 202, res.text
    assert res.json()["body"] == body["redacted_text"] and res.json()["redacted"] is True


def test_a_stale_print_asks_again(client):
    chat = new_thread(client)
    text = f"clé {secret()}"
    other = asked(send(client, chat, f"autre {secret()}"), f"autre {secret()}")
    asked(send(client, chat, text, confirm=other["redacted_sha256"]), text)
    first = asked(send(client, chat, text), text)
    changed = text + " !"
    asked(send(client, chat, changed, confirm=first["redacted_sha256"]), changed)
    assert written(client) == (0, 0)


def test_a_wrong_print_on_an_unmasked_text_asks_too(client):
    chat = new_thread(client)
    res = send(client, chat, "pont levis", confirm="0" * 64)
    body = asked(res, "pont levis")
    assert body["redacted_text"] == "pont levis"
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 0
    assert send(client, chat, "pont levis", confirm=body["redacted_sha256"]).status_code == 202
    other = new_thread(client)
    assert send(client, other, "pont levis").status_code == 202


@pytest.mark.parametrize("print_", ["A" * 64, "0" * 63, "0" * 65, "g" * 64])
def test_a_print_of_the_wrong_shape_is_a_422(client, print_):
    res = send(client, new_thread(client), "pont", confirm=print_)
    assert res.status_code == 422 and print_ not in res.text


def test_a_replay_is_the_same_message(client):
    chat, key = new_thread(client), api_key()
    first = send(client, chat, "pont", key=key)
    again = send(client, chat, "pont", key=key)
    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json() | {"measured_at": None} == first.json() | {"measured_at": None}
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 1


def test_a_replay_gives_the_message_as_it_is_now(client):
    chat, key = new_thread(client), api_key()
    first = send(client, chat, "pont", key=key).json()
    raw(client, "UPDATE chat_messages SET state = 'failed', state_code = 'restart_not_sent'")
    res = send(client, chat, "pont", key=key)
    assert res.status_code == 200 and res.json()["id"] == first["id"]
    assert (res.json()["state"], res.json()["state_code"]) == ("failed", "restart_not_sent")


def test_a_confirmed_text_replays_without_its_print(client):
    chat, key = new_thread(client), api_key()
    text = f"clé {secret()}"
    body = asked(send(client, chat, text, key=key), text)
    sent = send(client, chat, text, key=key, confirm=body["redacted_sha256"]).json()
    res = send(client, chat, text, key=key)
    assert res.status_code == 200 and res.json()["id"] == sent["id"]


def test_a_key_reused_for_another_text_is_refused(client):
    chat, key = new_thread(client), api_key()
    send(client, chat, "pont", key=key)
    raw(client, "UPDATE chat_messages SET state = 'answered'")  # the thread is free again
    mark = marker()
    res = send(client, chat, mark, key=key)
    assert res.status_code == 409 and detail(res)["code"] == "client_key_reused"
    assert mark not in res.text
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 1


def test_a_key_is_unique_per_thread(client):
    key = api_key()
    assert send(client, new_thread(client), "pont", key=key).status_code == 202
    assert send(client, new_thread(client), "pont", key=key).status_code == 202
