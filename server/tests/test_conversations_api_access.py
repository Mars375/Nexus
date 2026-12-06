"""Who may read the conversation index (ADR-025 D11, C10): humans only, checked before any
read or validation; `no-store` on every answer (O11); nothing reaches the WebSocket."""

import pytest
from conftest import ActorClient, tailscale_json
from conversations_api_support import detail, enabled_settings, seed
from fastapi import APIRouter, FastAPI

from nexus import actors, live
from nexus.app import create_app
from nexus.auth.deps import Authenticated
from nexus.conversations import queries, search

AGENTS = sorted(actors.AGENTS)
ROUTES = ["/api/conversations", "/api/conversations/nx-conv-1",
          "/api/conversations/nx-conv-1/messages", "/api/conversations/search?q=pont",
          "/api/conversation-sources", "/api/conversations/messages/nx-msg-1"]


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path)


def conversation_paths(app: FastAPI) -> list[tuple[str, str]]:
    paths = app.openapi().get("paths", {})
    return sorted((method.upper(), path) for path, ops in paths.items()
                  if path.startswith("/api/conversation") for method in ops)


def fill(path: str) -> str:
    return path.replace("{conv_ref}", "nx-conv-1").replace("{msg_ref}", "nx-msg-1")


def agents_not_refused(client, app: FastAPI) -> list[str]:
    offenders = []
    for method, path in conversation_paths(app):
        for agent in AGENTS:
            res = client.request(method, fill(path), headers=client.headers_for(agent), json={})
            if res.status_code != 403 or detail(res).get("code") != "human_only":
                offenders.append(f"{agent} {method} {path} → {res.status_code}")
    return offenders


def test_every_conversation_route_refuses_every_agent(client):
    assert len(conversation_paths(client.app)) >= 7
    assert agents_not_refused(client, client.app) == []


def test_the_walker_fails_on_a_route_without_the_human_check(settings):
    app = create_app(settings, nodes_runner=tailscale_json)
    toy = APIRouter(prefix="/api", dependencies=Authenticated)

    @toy.get("/conversations-oops")
    def oops() -> dict:
        return {}

    app.include_router(toy)
    with ActorClient(app) as client:
        offenders = agents_not_refused(client, app)
    assert any("/api/conversations-oops" in o for o in offenders)


def test_the_refusal_comes_before_validation_and_lookup(client):
    helios = client.headers_for("helios")
    for url in ["/api/conversations/search?q=", "/api/conversations/search?q=" + "a" * 201,
                "/api/conversations?limit=0", "/api/conversations?before=x",
                "/api/conversations/search", "/api/conversations/nx-conv-999999",
                "/api/conversations/nx-conv-x", "/api/conversations/nx-conv-1/messages?after=x"]:
        res = client.get(url, headers=helios)
        assert res.status_code == 403, url
        assert detail(res)["code"] == "human_only"


def test_an_agent_never_reaches_a_read(client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("lecture atteinte")

    for module in (queries, search):
        for name in dir(module):
            if not name.startswith("_") and callable(getattr(module, name)) \
                    and getattr(getattr(module, name), "__module__", "") == module.__name__:
                monkeypatch.setattr(module, name, boom)
    for url in ROUTES:
        assert client.get(url, headers=client.headers_for("codex")).status_code == 403, url


def test_a_header_naming_another_actor_is_still_a_mismatch(client):
    res = client.get("/api/conversations", headers={**client.headers_for("loic"),
                                                    "X-Nexus-Actor": "helios"})
    assert res.status_code == 403 and detail(res)["code"] == "actor_mismatch"


def test_no_token_is_401(anonymous):
    for url in ROUTES:
        res = anonymous.get(url)
        assert res.status_code == 401 and detail(res)["code"] == "auth_required", url


def test_a_revoked_token_is_401(client):
    from conversations_api_support import raw_sql

    headers = client.headers_for("loic")
    raw_sql(client, "UPDATE actor_tokens SET revoked_at = '2026-11-27T12:00:00+00:00'")
    res = client.get("/api/conversations", headers=headers)
    assert res.status_code == 401 and detail(res)["code"] == "invalid_token"


def test_loic_reads_every_route_and_nothing_is_cached(client):
    seed(client, bodies=["pont levis"])
    for url in ROUTES:
        res = client.get(url)
        assert res.status_code == 200, (url, res.text)
        assert res.headers["cache-control"] == "no-store", url


def test_an_ingestion_emits_nothing_on_the_websocket(client):
    with client.app.state.sessionmaker() as session:
        cursor = live.current_cursor(session)
    seed(client, bodies=["rien en direct"])
    with client.app.state.sessionmaker() as session:
        changes, _ = live.changes_since(session, cursor)
    assert changes == []
