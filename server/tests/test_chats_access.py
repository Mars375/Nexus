"""Who may use the native chat (plan lot 2 PR 2, N2, N25; cases 1 to 8): humans only, checked
before any validation or read; `no-store` on every success; nothing reaches the WebSocket nor
the event log."""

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
from conftest import ActorClient, tailscale_json
from fastapi import APIRouter, FastAPI

from nexus import actors, live, secrets
from nexus.app import create_app
from nexus.auth.deps import Authenticated
from nexus.chats import compose, queries, store

AGENTS = sorted(actors.AGENTS)
READS = ["/api/chats", "/api/chats/nx-chat-1", "/api/chats/nx-chat-1/messages",
         "/api/chats/search?q=pont", "/api/chat-channels", "/api/chats/messages/nx-chatmsg-1"]
TASK = {"title": "Relancer", "objective": "Le correctif est fusionné"}


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def chat_paths(app: FastAPI) -> list[tuple[str, str]]:
    paths = app.openapi().get("paths", {})
    return sorted((method.upper(), path) for path, ops in paths.items()
                  if path.startswith("/api/chat") for method in ops)


def fill(path: str) -> str:
    return path.replace("{chat_ref}", "nx-chat-1").replace("{chat_msg_ref}", "nx-chatmsg-1")


def agents_not_refused(client, app: FastAPI) -> list[str]:
    offenders = []
    for method, path in chat_paths(app):
        for agent in AGENTS:
            res = client.request(method, fill(path), headers=client.headers_for(agent), json={})
            if res.status_code != 403 or detail(res).get("code") != "human_only":
                offenders.append(f"{agent} {method} {path} → {res.status_code}")
    return offenders


def test_every_chat_route_refuses_every_agent(client):
    new_thread(client)
    assert len(chat_paths(client.app)) >= 10
    assert agents_not_refused(client, client.app) == []


def test_the_walker_fails_on_a_route_without_the_human_check(settings):
    app = create_app(settings, nodes_runner=tailscale_json)
    toy = APIRouter(prefix="/api", dependencies=Authenticated)

    @toy.get("/chats-oops")
    def oops() -> dict:
        return {}

    app.include_router(toy)
    with ActorClient(app) as client:
        offenders = agents_not_refused(client, app)
    assert any("/api/chats-oops" in o for o in offenders)


def test_the_refusal_comes_before_validation_and_lookup(client):
    helios = client.headers_for("helios")
    for url in ["/api/chats?limit=0", "/api/chats?before=x", "/api/chats/search",
                "/api/chats/search?q=", "/api/chats/nx-chat-999999", "/api/chats/nx-chat-x",
                "/api/chats/nx-chat-1/messages?after=x", "/api/chats/messages/nx-chatmsg-x"]:
        res = client.get(url, headers=helios)
        assert res.status_code == 403 and detail(res)["code"] == "human_only", url
    posts = [
        ("POST", "/api/chats", {"agent": "helios", "extra": 1}),
        ("POST", "/api/chats", {"agent": "mnema"}),
        ("POST", "/api/chats/nx-chat-1/messages", {"text": "a" * 8001, "client_key": api_key()}),
        ("POST", "/api/chats/nx-chat-1/messages", {"text": "a", "client_key": "x", "y": 1}),
        ("POST", "/api/chats/nx-chat-999999/messages", {"text": "a", "client_key": api_key()}),
        ("DELETE", "/api/chats/nx-chat-1", {}),
        ("DELETE", "/api/chats/nx-chat-999999", {"confirm": True}),
        ("POST", "/api/chats/messages/nx-chatmsg-999999/tasks", TASK),
        ("POST", "/api/chats/messages/nx-chatmsg-1/tasks", {"title": ""}),
    ]
    for method, url, body in posts:
        res = client.request(method, url, headers=helios, json=body)
        assert res.status_code == 403 and detail(res)["code"] == "human_only", (method, url)


def test_a_malformed_body_is_refused_before_the_actor_without_echo(client):
    mark = marker()
    for method, url in [("POST", "/api/chats"), ("POST", "/api/chats/nx-chat-1/messages"),
                        ("DELETE", "/api/chats/nx-chat-1"),
                        ("POST", "/api/chats/messages/nx-chatmsg-1/tasks")]:
        res = client.request(method, url, headers={**client.headers_for("helios"),
                                                   "Content-Type": "application/json"},
                             content='{"text": "' + mark)
        assert res.status_code == 422, (method, url)
        assert detail(res)[0]["type"] == "json_invalid"
        assert mark not in res.text


def test_an_agent_never_reaches_a_read_nor_a_write(client, monkeypatch):
    chat = new_thread(client)
    send(client, chat)

    codex = client.headers_for("codex")  # issued before: issuing a token masks its label

    def boom(*_args, **_kwargs):
        raise AssertionError("lecture ou écriture atteinte")

    for module in (queries, store, compose):
        for name in dir(module):
            value = getattr(module, name)
            if not name.startswith("_") and callable(value) \
                    and getattr(value, "__module__", "") == module.__name__:
                monkeypatch.setattr(module, name, boom)
    monkeypatch.setattr(secrets, "redact", boom)
    for url in READS:
        assert client.get(url, headers=codex).status_code == 403, url
    calls = [("POST", "/api/chats", {"agent": "helios"}),
             ("POST", f"/api/chats/{chat}/messages", {"text": secret(), "client_key": api_key()}),
             ("DELETE", f"/api/chats/{chat}", {"confirm": True}),
             ("POST", "/api/chats/messages/nx-chatmsg-1/tasks", TASK)]
    for method, url, body in calls:
        assert client.request(method, url, headers=codex, json=body).status_code == 403, url


def test_no_token_is_401(anonymous):
    for url in READS:
        res = anonymous.get(url)
        assert res.status_code == 401 and detail(res)["code"] == "auth_required", url
    res = anonymous.post("/api/chats", json={"agent": "helios"})
    assert res.status_code == 401 and detail(res)["code"] == "auth_required"


def test_a_revoked_token_is_401(client):
    headers = client.headers_for("loic")
    raw(client, "UPDATE actor_tokens SET revoked_at = '2026-12-08T12:00:00+00:00'")
    res = client.get("/api/chats", headers=headers)
    assert res.status_code == 401 and detail(res)["code"] == "invalid_token"


def test_a_header_naming_another_actor_is_a_mismatch(client):
    res = client.get("/api/chats", headers={**client.headers_for("loic"),
                                            "X-Nexus-Actor": "helios"})
    assert res.status_code == 403 and detail(res)["code"] == "actor_mismatch"


def test_every_success_is_not_cached(client):
    res = client.post("/api/chats", json={"agent": "helios"})
    assert res.status_code == 201 and res.headers["cache-control"] == "no-store"
    chat = res.json()["id"]
    key = api_key()
    res = send(client, chat, "pont levis", key=key)
    assert res.status_code == 202 and res.headers["cache-control"] == "no-store"
    message = res.json()["id"]
    res = send(client, chat, "pont levis", key=key)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    for url in READS[:-1] + [f"/api/chats/messages/{message}"]:
        res = client.get(url.replace("nx-chat-1", chat))
        assert res.status_code == 200, (url, res.text)
        assert res.headers["cache-control"] == "no-store", url
    res = client.post(f"/api/chats/messages/{message}/tasks", json=TASK)
    assert res.status_code == 201 and res.headers["cache-control"] == "no-store"
    other = new_thread(client)
    res = send(client, other, f"clé {secret()}")
    assert res.status_code == 409 and detail(res)["code"] == "redaction_confirm_required"
    assert res.headers["cache-control"] == "no-store"
    res = client.request("DELETE", f"/api/chats/{chat}", json={"confirm": True})
    assert res.status_code == 204 and res.headers["cache-control"] == "no-store"
    assert res.content == b""


def test_nothing_reaches_the_websocket_nor_the_event_log(client):
    with client.app.state.sessionmaker() as session:
        cursor = live.current_cursor(session)
    events = scalar(client, "SELECT count(*) FROM events")
    chat = new_thread(client)
    assert send(client, chat, "rien en direct").status_code == 202
    res = client.request("DELETE", f"/api/chats/{chat}", json={"confirm": True})
    assert res.status_code == 204
    with client.app.state.sessionmaker() as session:
        changes, _ = live.changes_since(session, cursor)
    assert changes == []
    assert scalar(client, "SELECT count(*) FROM events") == events
