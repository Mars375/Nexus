"""Who may read the Inbox (Phase 4, ADR-028 I2; plan A1a cases 1 to 5): humans only, checked
before any validation or read; `no-store` on every success."""

import pytest
from fastapi import FastAPI
from inbox_support import ask_loic, detail, secret
from sqlalchemy.exc import OperationalError

from nexus import actors
from nexus.inbox import sections

AGENTS = sorted(actors.AGENTS)


def inbox_paths(app: FastAPI) -> list[tuple[str, str]]:
    paths = app.openapi().get("paths", {})
    return sorted((method.upper(), path) for path, ops in paths.items()
                  if path.startswith("/api/inbox") for method in ops)


def test_every_inbox_route_refuses_every_agent(client):
    ask_loic(client)
    routes = inbox_paths(client.app)
    assert ("GET", "/api/inbox") in routes
    offenders = []
    for method, path in routes:
        for agent in AGENTS:
            res = client.request(method, path, headers=client.headers_for(agent))
            if res.status_code != 403 or detail(res).get("code") != "human_only":
                offenders.append(f"{agent} {method} {path} → {res.status_code}")
    assert offenders == []


@pytest.mark.parametrize("limit", ["0", "201", "abc", "true", None])
def test_the_refusal_comes_before_validation_and_validation_echoes_nothing(client, limit):
    value = secret() if limit is None else limit
    res = client.get("/api/inbox", params={"limit": value}, headers=client.headers_for("helios"))
    assert res.status_code == 403 and detail(res)["code"] == "human_only"
    res = client.get("/api/inbox", params={"limit": value})
    assert res.status_code == 422
    assert secret() not in res.text  # the received value is never echoed


def test_an_agent_never_reaches_a_read(client, monkeypatch):
    codex = client.headers_for("codex")  # issued before: issuing a token is a write

    def boom(*_args, **_kwargs):
        raise AssertionError("lecture atteinte")

    monkeypatch.setattr("nexus.inbox.api.snapshot", boom)
    monkeypatch.setattr(sections, "SECTIONS", (sections.Section("asks", "nexus.db", boom),))
    res = client.get("/api/inbox", headers=codex)
    assert res.status_code == 403 and detail(res)["code"] == "human_only"


def test_no_token_is_401(anonymous):
    res = anonymous.get("/api/inbox")
    assert res.status_code == 401 and detail(res)["code"] == "auth_required"


def test_a_header_naming_another_actor_is_a_mismatch(client):
    res = client.get("/api/inbox", headers={**client.headers_for("loic"),
                                            "X-Nexus-Actor": "helios"})
    assert res.status_code == 403 and detail(res)["code"] == "actor_mismatch"


def test_every_success_is_not_cached(client, monkeypatch):
    res = client.get("/api/inbox")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"

    def locked(_context):
        raise OperationalError("SELECT 1", {}, Exception("database is locked"))

    monkeypatch.setattr(sections, "SECTIONS", (sections.Section("asks", "nexus.db", locked),))
    res = client.get("/api/inbox")
    assert res.status_code == 200 and res.json()["asks"]["state"] == "unknown"
    assert res.headers["cache-control"] == "no-store"
