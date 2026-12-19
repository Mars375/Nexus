"""Contrat ADR-005 : toute entité renvoyée par une route GET /api/… porte sa provenance.

Le test parcourt les routes déclarées : une nouvelle route est vérifiée sans qu'il faille
l'ajouter ici, et un paramètre de chemin inconnu fait échouer le test au lieu d'être ignoré.
"""

import sys
from datetime import datetime

import pytest
from chats_support import new_thread, seed_out
from conversations_api_support import enabled_settings, message_ids
from conversations_api_support import seed as seed_conversation
from cron_hermes_support import cron_dir, write_jobs, write_ticker
from runs_support import dispatch, register

from nexus.chats.settings import ChatSettings
from nexus.cron_hermes.settings import CronSettings

AT = "2026-09-29T09:05:00+02:00"
# Query parameters a route requires; `q` must match a seeded message (an empty `hits` list would
# leave nothing to check).
QUERY = {"/api/conversations/search": {"q": "pont"}, "/api/chats/search": {"q": "pont"}}


@pytest.fixture
def settings(tmp_path):
    # Both conversation readers set: without them the API hides every seeded conversation (O3).
    # The chat channel on (a Hermes binary that does not exist: nothing is registered nor run).
    # The Hermes cron folder set, on files built here (PR A3a): the `cron` section is read.
    folder = cron_dir(tmp_path)
    write_jobs(folder)
    write_ticker(folder)
    return enabled_settings(tmp_path, chats=ChatSettings(hermes_gateway=True),
                            hermes_bin=str(tmp_path / "pas-de-hermes"),
                            cron=CronSettings(hermes_dir=folder))


def fill_path(path: str, values: dict[str, str]) -> str:
    names = [part[1:-1] for part in path.split("/") if part.startswith("{")]
    missing = [name for name in names if name not in values]
    if missing:
        raise AssertionError(
            f"paramètre de chemin sans valeur de test : {missing} dans {path} — "
            "ajoute sa valeur au dict renvoyé par seed() dans test_provenance_contract.py"
        )
    return path.format(**values)


def entities(body) -> list:
    """Entités affichables d'une réponse, selon la règle de la spec."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict) and "source" in body:
        return [body]
    if isinstance(body, dict):
        children = []
        for value in body.values():
            if isinstance(value, dict):
                children.append(value)
            elif isinstance(value, list):
                children.extend(value)
        return children or [body]
    return [body]


def check_entity(entity) -> None:
    assert isinstance(entity, dict), f"entité non objet : {entity!r}"
    assert isinstance(entity.get("source"), str) and entity["source"].strip(), entity
    measured = entity.get("measured_at")
    assert isinstance(measured, str), f"measured_at manquant : {entity}"
    assert datetime.fromisoformat(measured).tzinfo is not None, f"sans fuseau : {measured}"
    if "source_url" in entity and entity["source_url"] is not None:
        assert str(entity["source_url"]).startswith("https://"), entity["source_url"]


def seed(client) -> dict[str, str]:
    res = client.post("/api/tasks", json={"title": "Pont", "objective": "Lire",
                                          "next_action": "lancer"})
    assert res.status_code == 201, (
        f"POST /api/tasks → {res.status_code} {res.text}"
    )
    task = res.json()["id"]
    res = client.post(f"/api/tasks/{task}/comments", json={"body": "noté"})
    assert res.status_code == 201, (
        f"POST /api/tasks/{{task}}/comments → {res.status_code} {res.text}"
    )
    res = client.post("/api/events", json={
        "id": "evt_contract", "at": AT, "actor": "helios", "kind": "claimed",
        "subject": "je prends", "task": task,
    })
    assert res.status_code == 201, (
        f"POST /api/events → {res.status_code} {res.text}"
    )
    event = res.json()["id"]
    res = client.post("/api/events", json={
        "id": "evt_contract_ask", "at": AT, "actor": "mnema", "kind": "question",
        "subject": "Quelle version ?", "needs": ["loic"], "task": task,
    })
    assert res.status_code == 201, (
        f"POST /api/events (question) → {res.status_code} {res.text}"
    )
    approval = res.json()["effects"][0]["approval"]
    # An answered approval carries its response: its entities must keep their provenance too.
    res = client.post(f"/api/approvals/{approval}/answer", json={"text": "Version 2"})
    assert res.status_code == 200, (
        f"POST /api/approvals/{{approval}}/answer → {res.status_code} {res.text}"
    )
    # A run (ADR-023): the dispatch route needs an adapter, here the fake one of the tests.
    register(client)
    res = dispatch(client, task)
    assert res.status_code == 201, f"POST /api/tasks/{{task}}/runs → {res.status_code} {res.text}"
    run = res.json()["id"]
    conversation = seed_conversation(client, bodies=["Pont levis", "pont suspendu"])
    message = message_ids(client, conversation)[0]
    # A native thread, an outgoing message and an incoming one (ADR-027).
    chat = new_thread(client)
    chat_message = seed_out(client, chat, "queued", body="pont levis")
    seed_out(client, chat, "received", body="pont suspendu", direction="in")
    return {"task_ref": task, "event_ref": event, "approval_ref": approval,
            "run_ref": run, "conv_ref": conversation, "msg_ref": f"nx-msg-{message}",
            "chat_ref": chat, "chat_msg_ref": f"nx-chatmsg-{chat_message}"}


def api_get_routes(app) -> list[str]:
    # Sur FastAPI 0.141, les routeurs inclus avec app.include_router() ne sont pas aplatis
    # dans app.routes (restent des objets _IncludedRouter) : on énumère app.openapi()["paths"].
    paths = app.openapi().get("paths", {})
    return sorted(
        path for path in paths
        if path.startswith("/api/") and "get" in paths[path]
    )


def required_query(app, path: str) -> dict[str, str]:
    """The test values of the query parameters `path` requires; fails loudly on a missing one."""
    params = app.openapi()["paths"][path]["get"].get("parameters", [])
    required = [p["name"] for p in params if p.get("in") == "query" and p.get("required")]
    values = QUERY.get(path, {})
    missing = [name for name in required if name not in values]
    if missing:
        raise AssertionError(
            f"paramètre de requête obligatoire sans valeur de test : {missing} dans {path} — "
            "ajoute sa valeur à QUERY dans test_provenance_contract.py"
        )
    return values


def test_every_api_get_route_returns_entities_with_provenance(client):
    values = seed(client)
    routes = api_get_routes(client.app)
    assert routes, "aucune route GET /api/ trouvée"
    for path in routes:
        res = client.get(fill_path(path, values), params=required_query(client.app, path))
        assert res.status_code == 200, f"{path} → {res.status_code} {res.text}"
        found = entities(res.json())
        if isinstance(res.json(), list):
            assert found, f"{path} : aucune entité à vérifier"
        for entity in found:
            check_entity(entity)


def test_the_walker_sees_a_read_cron_section(client):
    body = client.get("/api/planning").json()
    assert body["cron"]["state"] == "ok" and body["cron"]["total"] == 1
    assert body["cron"] in entities(body)
    check_entity(body["cron"])


def test_the_walker_sees_every_router(client):
    # Régression contre FastAPI 0.141 : app.routes ne contient pas les routeurs inclus aplatis.
    routes = api_get_routes(client.app)
    assert "/api/tasks" in routes, "routeur tasks oublié"
    assert "/api/tasks/{task_ref}/history" in routes, "routeur tasks.history oublié"
    assert "/api/events/{event_ref}" in routes, "routeur events oublié"
    assert "/api/approvals/{approval_ref}" in routes, "routeur approvals oublié"
    assert "/api/conversations" in routes, "routeur conversations oublié"
    assert "/api/conversation-sources" in routes, "routeur conversation-sources oublié"
    assert "/api/chats/{chat_ref}" in routes, "routeur chats oublié"
    assert "/api/chat-channels" in routes, "routeur chat-channels oublié"
    assert "/api/inbox" in routes, "routeur inbox oublié"
    assert "/api/planning" in routes, "routeur planning oublié"


def test_a_required_query_parameter_without_a_value_fails_loudly(client, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "QUERY", {})
    with pytest.raises(AssertionError, match="QUERY"):
        required_query(client.app, "/api/conversations/search")


def test_the_checker_catches_a_missing_measured_at():
    with pytest.raises(AssertionError):
        for entity in entities({"version": "1", "backup": {"source": "x"}}):
            check_entity(entity)


def test_the_checker_checks_lists_inside_a_composite():
    with pytest.raises(AssertionError):
        for entity in entities({"version": "1", "items": [{"source": "x"}]}):
            check_entity(entity)
    # avec un sous-objet valide à côté : l'ancienne règle ignorait la liste en silence
    body = {"db": {"source": "x", "measured_at": AT}, "items": [{"source": "x"}]}
    with pytest.raises(AssertionError):
        for entity in entities(body):
            check_entity(entity)


def test_the_checker_ignores_nested_data_of_an_entity():
    event = {"source": "nexus.db", "measured_at": AT, "payload": {"x": 1}, "effects": [{"a": 1}]}
    for entity in entities(event):
        check_entity(entity)


def test_an_unknown_path_parameter_fails_loudly():
    with pytest.raises(AssertionError, match="seed"):
        fill_path("/api/things/{thing_ref}", {"task_ref": "nx-task-1"})


def test_source_url_must_be_https():
    with pytest.raises(AssertionError):
        check_entity({"source": "telegram", "measured_at": AT, "source_url": "javascript:x"})
