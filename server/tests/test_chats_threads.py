"""Threads and the channel state (plan lot 2 PR 2, N12, N14, N15, N22; cases 15 to 22)."""

import re
from dataclasses import replace
from datetime import datetime

import pytest
from chats_support import (
    chat_settings,
    detail,
    forbid_processes,
    new_thread,
    raw,
    scalar,
    secret,
    seed_out,
)
from conftest import ActorClient, tailscale_json

from nexus.app import create_app
from nexus.chats import store
from nexus.chats.settings import ChatSettings

HIDDEN = ("hermes_session_id", "hermes_profile", "transcript_cursor")


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def app_client(settings):
    return ActorClient(create_app(settings, nodes_runner=tailscale_json))


def channel_off(client):
    app = client.app
    app.state.settings = replace(app.state.settings, chats=ChatSettings())


def at_instants(monkeypatch, *stamps):
    """`store.now` gives these instants, one per call."""
    values = iter(datetime.fromisoformat(s) for s in stamps)
    monkeypatch.setattr(store, "now", lambda: next(values))


def test_loic_creates_a_thread_without_calling_hermes(client):
    res = client.post("/api/chats", json={"agent": "helios"})
    assert res.status_code == 201, res.text
    body = res.json()
    assert re.fullmatch(r"nx-chat-[1-9][0-9]*", body["id"])
    assert body["last_message_at"] == body["created_at"]
    assert (body["message_count"], body["title"], body["channel"], body["agent"],
            body["created_by"], body["source"]) == (0, None, "hermes-gateway", "helios", "loic",
                                                    "nexus.db")
    assert not any(name in body for name in HIDDEN)


@pytest.mark.parametrize("changes", [
    {"chats": ChatSettings(), "hermes_bin": None},
    {"hermes_bin": None},
    {"chats": ChatSettings()},
], ids=["default", "switch-only", "binary-only"])
def test_no_thread_without_the_channel(tmp_path, changes):
    with app_client(chat_settings(tmp_path, **changes)) as client:
        res = client.post("/api/chats", json={"agent": "helios"})
        assert res.status_code == 409 and detail(res)["code"] == "channel_disabled"
        assert scalar(client, "SELECT count(*) FROM chat_threads") == 0


@pytest.mark.parametrize("body", [
    {"agent": "mnema"}, {"agent": "loic"}, {"agent": ""}, {}, {"agent": "helios", "x": 1},
    {"agent": "helios", "title": "t" * 201}, {"agent": "helios", "title": 3},
], ids=["mnema", "loic", "empty", "absent", "unknown-field", "title-201", "title-number"])
def test_a_bad_thread_body_is_a_422(client, body):
    assert client.post("/api/chats", json=body).status_code == 422
    assert scalar(client, "SELECT count(*) FROM chat_threads") == 0


@pytest.mark.parametrize(("title", "stored"), [
    (f"titre {secret()}", "titre [REDACTED]"),
    ("t" * 200, "t" * 200),
    ("   ", None),
    ("", None),
    ("pont\x02levis\x00", "pontlevis"),
], ids=["secret", "200", "blank", "empty", "control"])
def test_the_title_is_masked_and_cleaned(client, title, stored):
    res = client.post("/api/chats", json={"agent": "helios", "title": title})
    assert res.status_code == 201, res.text
    assert res.json()["title"] == stored
    assert client.get(f"/api/chats/{res.json()['id']}").json()["title"] == stored


def ids(client, **params) -> list[str]:
    res = client.get("/api/chats", params=params)
    assert res.status_code == 200, res.text
    return [c["id"] for c in res.json()["chats"]]


def test_the_list_is_newest_first_by_instant_then_id(client, monkeypatch):
    # The autumn DST change: 02:15+01:00 comes after 02:30+02:00 (checklist §7).
    at_instants(monkeypatch, "2026-10-25T02:30:00+02:00", "2026-10-25T02:15:00+01:00",
                "2026-10-25T01:00:00+00:00", "2026-10-25T01:00:00+00:00",
                "2026-10-25T00:00:00.000001+00:00")
    first, second, third, fourth, fifth = (new_thread(client) for _ in range(5))
    # 01:15Z, then 01:00Z twice (the higher id first), 00:30Z, then 00:00:00.000001Z.
    assert ids(client) == [second, fourth, third, first, fifth]


def test_a_thread_that_receives_a_message_moves_up(client, monkeypatch):
    at_instants(monkeypatch, "2026-12-08T09:00:00+01:00", "2026-12-08T10:00:00+01:00")
    older, newer = new_thread(client), new_thread(client)
    assert ids(client) == [newer, older]
    raw(client, "UPDATE chat_threads SET last_message_at = '2026-12-08T10:00:01+00:00' "
                "WHERE id = :id", id=int(older.removeprefix("nx-chat-")))
    assert ids(client) == [older, newer]


def test_pages_have_no_duplicate_nor_gap(client, monkeypatch):
    at_instants(monkeypatch, *(["2026-12-08T09:00:00+00:00"] * 3
                               + ["2026-12-08T08:00:00+00:00"] * 4))
    made = [new_thread(client) for _ in range(7)]
    seen, cursor = [], None
    while True:
        res = client.get("/api/chats", params={"limit": 2} | ({"before": cursor} if cursor else {}))
        page = res.json()
        seen += [c["id"] for c in page["chats"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
        assert cursor.startswith("c1.")
    assert seen == ids(client, limit=100)
    assert sorted(seen) == sorted(made) and len(set(seen)) == 7


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}])
def test_list_bounds(client, params):
    assert client.get("/api/chats", params=params).status_code == 422


@pytest.mark.parametrize("cursor", ["m1.2026-12-08T09:00:00+00:00.1", "c1.pas-un-instant.1",
                                    "zq-forgé"])
def test_a_foreign_cursor_is_refused_without_echo(client, cursor):
    res = client.get("/api/chats", params={"before": cursor})
    assert res.status_code == 422 and detail(res)["code"] == "invalid_cursor"
    assert cursor not in res.text


def current(client, chat) -> dict | None:
    res = client.get(f"/api/chats/{chat}")
    assert res.status_code == 200, res.text
    found = res.json()["current_outgoing"]
    # C22, PR 4a, 4b, 4c: the code of the held message is `reply_timeout`.
    served = {"unknown": ["readback", "stop", "abandon"], "failed": ["retry"]}
    state = None if found is None else found["state"]
    assert res.json()["pending_actions"] == served.get(state, [])
    assert not any(name in res.json() for name in HIDDEN)
    return found


def test_the_detail_names_the_current_outgoing_message(client):
    chat = new_thread(client)
    assert current(client, chat) is None
    queued = seed_out(client, chat, "queued")
    seed_out(client, chat, "received", direction="in")
    assert current(client, chat) == {"message": f"nx-chatmsg-{queued}", "state": "queued",
                                     "state_code": None}
    other = new_thread(client)
    holding = seed_out(client, other, "unknown", code="reply_timeout")
    seed_out(client, other, "failed", code="gateway_down")  # newer, but settled
    assert current(client, other)["message"] == f"nx-chatmsg-{holding}"
    settled = new_thread(client)
    seed_out(client, settled, "answered")
    last = seed_out(client, settled, "failed", code="restart_not_sent")
    assert current(client, settled) == {"message": f"nx-chatmsg-{last}", "state": "failed",
                                        "state_code": "restart_not_sent"}


@pytest.mark.parametrize("ref", ["nx-chat-0", "nx-chat-01", "nx-chat-²", "nx-chat-١",
                                 "nx-chat-" + "1" * 13, "nx-chat-1 ", "nx-chat-999999",
                                 "nx-conv-1", "zq-forgé"])
def test_an_unknown_reference_is_a_404_without_echo(client, ref):
    new_thread(client)
    for url in (f"/api/chats/{ref}", f"/api/chats/{ref}/messages"):
        res = client.get(url)
        assert res.status_code == 404, (url, res.status_code)
        assert detail(res) == {"code": "not_found", "message": "discussion introuvable"}


def test_a_deleted_thread_is_a_404(client):
    chat = new_thread(client)
    raw(client, "DELETE FROM chat_threads")
    assert client.get(f"/api/chats/{chat}").status_code == 404


def test_reads_work_with_the_channel_off(client):
    chat = new_thread(client)
    message = seed_out(client, chat, "queued", body="pont levis")
    channel_off(client)
    for url in ["/api/chats", f"/api/chats/{chat}", f"/api/chats/{chat}/messages",
                "/api/chats/search?q=pont", f"/api/chats/messages/nx-chatmsg-{message}",
                "/api/chat-channels"]:
        assert client.get(url).status_code == 200, url


def channels(client) -> tuple[dict, str]:
    res = client.get("/api/chat-channels")
    assert res.status_code == 200
    [channel] = res.json()["channels"]
    return channel, res.text


@pytest.mark.parametrize(("changes", "expected"), [
    ({"chats": ChatSettings(), "hermes_bin": None}, (False, "disabled", "channel_off")),
    ({"chats": ChatSettings()}, (False, "disabled", "channel_off")),
    ({"hermes_bin": None}, (False, "disabled", "hermes_bin_missing")),
    # PR 3a: the switch and a binary that does not exist: checked, without any process.
    ({}, (True, "unavailable", "hermes_bin_missing")),
], ids=["off", "binary-only", "switch-only", "on"])
def test_the_channel_state_comes_from_the_settings_alone(tmp_path, changes, expected):
    settings = chat_settings(tmp_path, hermes_profile="profilzq", **changes)
    with app_client(settings) as client:
        channel, text = channels(client)
    assert (channel["enabled"], channel["state"], channel["code"]) == expected
    assert channel["channel"] == "hermes-gateway" and channel["agents"] == ["helios"]
    if channel["enabled"]:
        assert channel["last_check_at"] is not None and channel["source"] == "hermes-gateway"
    else:
        assert channel["last_check_at"] is None and channel["source"] == "nexus.settings"
    for leak in ("pas-de-hermes", "ws://", "profilzq", "port", str(tmp_path).replace("\\", "/")):
        assert leak not in text.replace("\\\\", "/")
