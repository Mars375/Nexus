"""Who may read the Planning (Phase 4, ADR-028 I2; plan A2a §2): humans only, checked before any
validation or read; `no-store` on every success; an invalid window is a 422 that echoes nothing."""

import pytest
from fastapi import FastAPI
from inbox_support import detail, secret
from planning_support import new_task
from sqlalchemy.exc import OperationalError

from nexus import actors
from nexus.planning import sections

AGENTS = sorted(actors.AGENTS)
INVALID = [
    {"days": "0"}, {"days": "63"}, {"days": "abc"}, {"days": "1.5"},
    {"from": "2026-13-01"}, {"from": "2026-02-30"}, {"from": "20261219"},
    {"from": "2026-12-19T00:00"}, {"from": " 2026-12-19"}, {"from": "9999-12-31"},
    {"from": "0001-01-01"}, {"from": "1999-12-31"}, {"from": "3000-01-01"}, {"from": ""},
    {"from": None}, {"days": None},
]


def planning_paths(app: FastAPI) -> list[tuple[str, str]]:
    paths = app.openapi().get("paths", {})
    return sorted((method.upper(), path) for path, ops in paths.items()
                  if path.startswith("/api/planning") for method in ops)


def test_every_planning_route_refuses_every_agent(client):
    new_task(client)
    routes = planning_paths(client.app)
    assert ("GET", "/api/planning") in routes
    offenders = []
    for method, path in routes:
        for agent in AGENTS:
            res = client.request(method, path, headers=client.headers_for(agent))
            if res.status_code != 403 or detail(res).get("code") != "human_only":
                offenders.append(f"{agent} {method} {path} → {res.status_code}")
    assert offenders == []


@pytest.mark.parametrize("params", INVALID)
def test_the_refusal_comes_before_validation_and_validation_echoes_nothing(client, params):
    params = {key: secret() if value is None else value for key, value in params.items()}
    res = client.get("/api/planning", params=params, headers=client.headers_for("helios"))
    assert res.status_code == 403 and detail(res)["code"] == "human_only"
    res = client.get("/api/planning", params=params)
    assert res.status_code == 422
    assert secret() not in res.text  # the received value is never echoed
    for value in params.values():
        if len(value) > 3:
            assert value not in res.text


@pytest.mark.parametrize("params", [{"from": "2000-01-01", "days": "62"},
                                    {"from": "2999-12-31", "days": "62"},
                                    {"days": "1"}])
def test_the_bounds_of_the_window_are_accepted(client, params):
    assert client.get("/api/planning", params=params).status_code == 200


def test_an_agent_never_reaches_a_read(client, monkeypatch):
    codex = client.headers_for("codex")  # issued before: issuing a token is a write

    def boom(*_args, **_kwargs):
        raise AssertionError("lecture atteinte")

    monkeypatch.setattr("nexus.planning.api.snapshot", boom)
    monkeypatch.setattr(sections, "SECTIONS", (sections.Section("tasks", "nexus.db", boom),))
    res = client.get("/api/planning", headers=codex)
    assert res.status_code == 403 and detail(res)["code"] == "human_only"


def test_no_token_is_401(anonymous):
    res = anonymous.get("/api/planning")
    assert res.status_code == 401 and detail(res)["code"] == "auth_required"


def test_a_header_naming_another_actor_is_a_mismatch(client):
    res = client.get("/api/planning", headers={**client.headers_for("loic"),
                                               "X-Nexus-Actor": "helios"})
    assert res.status_code == 403 and detail(res)["code"] == "actor_mismatch"


def test_every_success_is_not_cached(client, monkeypatch):
    res = client.get("/api/planning")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"

    def locked(_context):
        raise OperationalError("SELECT 1", {}, Exception("database is locked"))

    monkeypatch.setattr(sections, "SECTIONS", (sections.Section("tasks", "nexus.db", locked),))
    res = client.get("/api/planning")
    assert res.status_code == 200 and res.json()["tasks"]["state"] == "unknown"
    assert res.headers["cache-control"] == "no-store"
