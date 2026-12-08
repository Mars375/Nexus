"""Reading a native thread: its page, the search and the place of a message (plan lot 2 PR 2,
N13, N16, N17, N22; cases 42 to 45)."""

from datetime import UTC, datetime, timedelta

import pytest
from chats_support import (
    chat_settings,
    detail,
    forbid_processes,
    marker,
    new_thread,
    raw,
    secret,
    seed_out,
    send,
)
from conversations_api_support import seed as seed_conversation

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
HIDDEN = ("client_key", "admission_id", "hermes_row_id")


@pytest.fixture
def settings(tmp_path):
    # The readers of the lot 1 set too: its search must never return a chat row, nor the reverse.
    return chat_settings(tmp_path, conv_claude_root=tmp_path / "projects",
                         conv_codex_root=tmp_path / "sessions")


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def a_thread(client, count: int = 5) -> tuple[str, list[int]]:
    """`count` settled messages, one a second, outgoing and incoming in turn; each incoming one
    answers the outgoing one before it."""
    chat, made = new_thread(client), []
    for i in range(count):
        if i % 2 == 0:
            made.append(seed_out(client, chat, "answered", body=f"question {i}",
                                 at=T0 + timedelta(seconds=i)))
        else:
            made.append(seed_out(client, chat, "received", body=f"réponse {i}", direction="in",
                                 at=T0 + timedelta(seconds=i), in_reply_to=made[-1]))
    return chat, made


def page(client, chat, **params) -> dict:
    res = client.get(f"/api/chats/{chat}/messages", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def numbers(body) -> list[int]:
    return [int(m["id"].removeprefix("nx-chatmsg-")) for m in body["messages"]]


def test_a_page_is_oldest_first_and_ends_on_the_last_messages(client):
    chat, made = a_thread(client)
    other, _ = a_thread(client, 2)
    whole = page(client, chat)
    assert numbers(whole) == made
    assert (whole["more_before"], whole["more_after"]) == (False, False)
    assert whole["thread"]["id"] == chat
    last = page(client, chat, limit=2)
    assert numbers(last) == made[3:]
    assert (last["more_before"], last["more_after"]) == (True, False)
    earlier = page(client, chat, limit=2, before=last["messages"][0]["cursor"])
    assert numbers(earlier) == made[1:3]
    assert (earlier["more_before"], earlier["more_after"]) == (True, True)
    later = page(client, chat, limit=2, after=whole["messages"][0]["cursor"])
    assert numbers(later) == made[1:3]
    assert (later["more_before"], later["more_after"]) == (True, True)
    end = page(client, chat, after=whole["messages"][-1]["cursor"])
    assert numbers(end) == [] and (end["more_before"], end["more_after"]) == (True, False)
    assert not set(numbers(page(client, other))) & set(made)


def test_a_message_shows_no_hidden_column_and_its_answer_link(client):
    chat, made = a_thread(client, 2)
    question, answer = page(client, chat)["messages"]
    for message in (question, answer):
        assert not any(name in message for name in HIDDEN)
        assert message["source"] == "nexus.db" and message["thread"] == chat
    assert answer["in_reply_to"] == f"nx-chatmsg-{made[0]}" and question["in_reply_to"] is None
    assert (answer["direction"], answer["author"], answer["state"]) == ("in", "helios",
                                                                        "received")


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201},
                                    {"after": "c1.2026-12-08T09:00:00+00:00.1"},
                                    {"before": "zq-forgé"}])
def test_bad_page_parameters_are_a_422_without_echo(client, params):
    chat, _ = a_thread(client, 1)
    res = client.get(f"/api/chats/{chat}/messages", params=params)
    assert res.status_code == 422
    assert "zq-forgé" not in res.text and "c1.2026" not in res.text


def test_after_and_before_together_conflict(client):
    chat, _ = a_thread(client, 1)
    cursor = page(client, chat)["messages"][0]["cursor"]
    res = client.get(f"/api/chats/{chat}/messages", params={"after": cursor, "before": cursor})
    assert res.status_code == 422 and detail(res)["code"] == "cursor_conflict"


def search(client, q, **params) -> list[dict]:
    res = client.get("/api/chats/search", params={"q": q} | params)
    assert res.status_code == 200, res.text
    return res.json()["hits"]


def test_the_masked_text_is_found_never_the_secret(client):
    chat, mark = new_thread(client), marker()
    text = f"{mark} jeton {secret()}"
    asked = send(client, chat, text)
    sent = send(client, chat, text, confirm=detail(asked)["redacted_sha256"]).json()
    [hit] = search(client, mark)
    assert (hit["message"], hit["thread"], hit["direction"], hit["author"]) == (
        sent["id"], chat, "out", "loic")
    assert hit["source"] == "nexus.db" and "\x02" in hit["snippet"]
    assert search(client, "ghp_AAAA") == [] and search(client, secret()[:12]) == []


def test_accents_are_folded(client):
    chat = new_thread(client)
    seed_out(client, chat, "answered", body="Café crème au comptoir")
    assert len(search(client, "cafe creme")) == 1


@pytest.mark.parametrize(("q", "code"), [("pont\x01", "query_control_char"),
                                         (" ".join("abcdefghi"), "query_too_many_terms"),
                                         ("!! ??", "query_empty")])
def test_the_rules_of_q_are_those_of_the_lot_1(client, q, code):
    res = client.get("/api/chats/search", params={"q": q})
    assert res.status_code == 422 and detail(res)["code"] == code


def test_the_snippet_is_bounded_and_leads_to_the_message(client):
    chat, mark = new_thread(client), marker()
    seed_out(client, chat, "answered", body="avant", at=T0)
    found = seed_out(client, chat, "answered", body="x" * 6000 + f" {mark} " + "y" * 6000,
                     at=T0 + timedelta(seconds=1))
    seed_out(client, chat, "answered", body="après", at=T0 + timedelta(seconds=2))
    [hit] = search(client, mark)
    assert len(hit["snippet"]) <= 300
    following = page(client, chat, after=hit["thread_cursor"], limit=1)
    assert numbers(following) == [found]


def test_the_two_searches_never_mix(client):
    mark = marker()
    seed_conversation(client, bodies=[f"{mark} index"])
    seed_out(client, new_thread(client), "answered", body=f"{mark} chat")
    [chat_hit] = search(client, mark)
    assert chat_hit["message"].startswith("nx-chatmsg-")
    lot1 = client.get("/api/conversations/search", params={"q": mark}).json()["hits"]
    assert [h["message"][:7] for h in lot1] == ["nx-msg-"]


def test_the_place_of_a_message(client):
    chat, made = a_thread(client, 2)
    out = client.get(f"/api/chats/messages/nx-chatmsg-{made[0]}").json()
    assert (out["message"], out["thread"], out["direction"], out["state"], out["state_code"],
            out["actions"]) == (f"nx-chatmsg-{made[0]}", chat, "out", "answered", None, [])
    assert "body" not in out and out["source"] == "nexus.db"
    following = page(client, chat, after=out["thread_cursor"], limit=1)
    assert numbers(following) == [made[0]]
    inc = client.get(f"/api/chats/messages/nx-chatmsg-{made[1]}").json()
    assert (inc["direction"], inc["state"], inc["state_code"], inc["actions"]) == (
        "in", None, None, None)


@pytest.mark.parametrize("ref", ["nx-chatmsg-0", "nx-msg-1", "nx-chatmsg-999999",
                                 "nx-chatmsg-01", "zq-forgé"])
def test_an_unknown_message_is_a_404_without_echo(client, ref):
    a_thread(client, 1)
    res = client.get(f"/api/chats/messages/{ref}")
    assert res.status_code == 404
    assert detail(res) == {"code": "not_found", "message": "message introuvable"}


def test_a_message_of_a_deleted_thread_is_a_404(client):
    _, made = a_thread(client, 1)
    raw(client, "DELETE FROM chat_threads")
    assert client.get(f"/api/chats/messages/nx-chatmsg-{made[0]}").status_code == 404


def test_fixed_paths_are_not_references(client):
    chat = new_thread(client)
    seed_out(client, chat, "answered", body="pont levis")
    assert len(search(client, "pont")) == 1
    res = client.get("/api/chats/messages/messages")
    assert res.status_code == 404 and detail(res)["message"] == "message introuvable"
