"""`GET /api/conversations` and `GET /api/conversations/{ref}` (ADR-025, PR 4): order, cursor
pages, filters, hidden sources (O3), NULL instants (O4), strict references, and a read that
does not wait for an ingestion write."""

import sqlite3
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from conversations_api_support import (
    T0,
    detail,
    enabled_settings,
    raw_sql,
    seed,
    without_roots,
)


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path)


def ids(res) -> list[str]:
    assert res.status_code == 200, res.text
    return [c["id"] for c in res.json()["conversations"]]


def walk(client, **params) -> list[str]:
    seen, cursor = [], None
    for _ in range(50):
        query = dict(params, **({"before": cursor} if cursor else {}))
        res = client.get("/api/conversations", params=query)
        seen += ids(res)
        cursor = res.json()["next_cursor"]
        if cursor is None:
            return seen
    raise AssertionError("pagination sans fin")


def test_newest_first_then_id_descending(client):
    a = seed(client, session="a", start=T0)
    b = seed(client, session="b", start=T0)
    c = seed(client, session="c", start=T0 + timedelta(minutes=1))
    assert ids(client.get("/api/conversations")) == [c, b, a]


def test_full_pagination_gives_each_conversation_once(client):
    refs = [seed(client, session=f"s{i}", start=T0 + timedelta(minutes=i % 3))
            for i in range(7)]
    seen = walk(client, limit=3)
    assert sorted(seen) == sorted(refs) and len(seen) == 7


def test_a_conversation_that_moves_between_pages_never_comes_twice(client):
    refs = [seed(client, session=f"s{i}", start=T0 + timedelta(minutes=i)) for i in range(5)]
    first = client.get("/api/conversations", params={"limit": 2}).json()
    seed(client, session="s0", bodies=["neuf"], start=T0 + timedelta(hours=1), first=10)
    rest = walk(client, limit=2, before=first["next_cursor"])
    seen = [c["id"] for c in first["conversations"]] + rest
    assert len(seen) == len(set(seen))
    assert ids(client.get("/api/conversations", params={"limit": 2}))[0] == refs[0]


def test_filters_source_and_exact_workspace(client):
    a = seed(client, session="a", workspace="F:\\Projet\\Nexus")
    b = seed(client, session="b", source="codex", workspace="F:\\Projet\\Nexus\\web")
    assert ids(client.get("/api/conversations", params={"source": "codex"})) == [b]
    assert ids(client.get("/api/conversations",
                          params={"workspace": "F:\\Projet\\Nexus"})) == [a]
    assert ids(client.get("/api/conversations", params={"workspace": "F:\\Projet"})) == []
    res = client.get("/api/conversations", params={"source": "inconnue-zq7"})
    assert res.status_code == 422 and "inconnue-zq7" not in res.text


def test_fold_hour_far_future_and_fraction_order(client):
    stamps = {
        "fold-late": datetime.fromisoformat("2026-10-25T02:15:00+01:00"),
        "fold-early": datetime.fromisoformat("2026-10-25T02:30:00+02:00"),
        "far": datetime.fromisoformat("9998-12-31T23:59:59.999999+00:00"),
        "whole": datetime(2026, 11, 1, 10, 0, 5, tzinfo=UTC),
        "fraction": datetime(2026, 11, 1, 10, 0, 5, 500000, tzinfo=UTC),
    }
    refs = {name: seed(client, session=name, at=[at]) for name, at in stamps.items()}
    expected = [refs[n] for n in ("far", "fraction", "whole", "fold-late", "fold-early")]
    assert ids(client.get("/api/conversations")) == expected
    assert walk(client, limit=1) == expected


@pytest.mark.parametrize("cursor", [
    "x", "c1.2026-11-27T12:00:00.1", "c1.2026-11-27T12:00:00.5.1","m1.2026-11-27T12:00:00+00:00.3",
    "c1.2026-11-27T12:00:00+00:00." + "1" * 13, "c1.9999-12-31T23:59:59-12:00.1",
    "c1.0001-01-01T00:00:00+12:00.1", "c1.2026-11-27T12:00:00.1+00:00." + "9" * 70,
    "c1.2026-13-45T12:00:00+00:00.1", "c1.2026-11-27T12:00:00+00:00.1\n",
])
def test_a_bad_cursor_is_refused_without_echo(client, cursor):
    res = client.get("/api/conversations", params={"before": cursor})
    assert res.status_code == 422
    assert detail(res)["code"] == "invalid_cursor"
    assert cursor.strip() not in res.text


def test_a_long_cursor_is_refused_with_the_same_code(client):
    res = client.get("/api/conversations", params={"before": "c1." + "1" * 78})
    assert res.status_code == 422 and detail(res)["code"] == "invalid_cursor"


@pytest.mark.parametrize("limit", ["0", "101", "true", "1.5", "-1"])
def test_limit_bounds(client, limit):
    assert client.get("/api/conversations", params={"limit": limit}).status_code == 422


def test_a_conversation_without_instants_is_not_listed_but_readable(client):
    a = seed(client, session="a")
    b = seed(client, session="b", start=T0 + timedelta(minutes=1))
    raw_sql(client, "UPDATE conversations SET last_message_at = NULL, started_at = NULL "
            "WHERE id = :id", id=int(a.removeprefix("nx-conv-")))  # never made by ingestion
    assert walk(client, limit=1) == [b]
    res = client.get(f"/api/conversations/{a}")
    assert res.status_code == 200 and res.json()["last_message_at"] is None


def test_a_source_without_setting_is_hidden_everywhere(client):
    a = seed(client, session="a", bodies=["cachalot"])
    m = client.get(f"/api/conversations/{a}/messages")
    assert m.status_code == 200
    without_roots(client)
    assert ids(client.get("/api/conversations")) == []
    claude = client.get("/api/conversation-sources").json()["sources"][0]
    assert (claude["state"], claude["conversations"], claude["messages"]) == ("disabled", 0, 0)
    assert client.get(f"/api/conversations/{a}").status_code == 404
    assert client.get(f"/api/conversations/{a}/messages").status_code == 404
    assert client.get("/api/conversations/search", params={"q": "cachalot"}).json()["hits"] == []
    client.app.state.conversations.settings = client.app.state.settings
    assert ids(client.get("/api/conversations")) == [a]


def test_hermes_rows_are_hidden_without_their_setting_and_shown_with_it(client, tmp_path):
    h = seed(client, source="hermes", session="20261105_143022_a1b2c3")
    assert ids(client.get("/api/conversations", params={"source": "hermes"})) == []
    assert client.get(f"/api/conversations/{h}").status_code == 404
    conversations = client.app.state.conversations
    conversations.settings = replace(conversations.settings,
                                     conv_hermes_db=tmp_path / "hermes" / "state.db")
    assert ids(client.get("/api/conversations", params={"source": "hermes"})) == [h]
    assert client.get(f"/api/conversations/{h}").json()["external_ref"] == (
        "hermes-session:20261105_143022_a1b2c3")


def test_missing_since_is_returned_and_listed(client):
    a = seed(client, session="a")
    raw_sql(client, "UPDATE conversations SET missing_since = :at", at="2026-11-27T13:00:00+00:00")
    body = client.get("/api/conversations").json()["conversations"]
    assert [c["id"] for c in body] == [a] and body[0]["missing_since"] is not None


def test_detail_fields_and_external_ref(client):
    a = seed(client, session="sess-1", title="Titre", workspace="F:\\Projet\\Ex")
    b = seed(client, session="sess-2", source="codex")
    body = client.get(f"/api/conversations/{a}").json()
    assert body["external_ref"] == "claude-session:sess-1"
    assert (body["source"], body["title"], body["workspace"]) == ("claude-code", "Titre",
                                                                  "F:\\Projet\\Ex")
    assert body["message_count"] == 1 and datetime.fromisoformat(body["measured_at"]).tzinfo
    assert client.get(f"/api/conversations/{b}").json()["external_ref"] == "codex-session:sess-2"


@pytest.mark.parametrize("ref", ["nx-conv-0", "nx-conv-²", "nx-conv-" + "1" * 13, "7",
                                 "nx-conv-", "nx-conv-x", "nx-conv-999999", "NX-CONV-1"])
def test_a_bad_or_unknown_reference_is_404_without_echo(client, ref):
    seed(client)
    res = client.get(f"/api/conversations/{ref}")
    assert res.status_code == 404, ref
    assert detail(res) == {"code": "not_found", "message": "conversation introuvable"}


def test_a_purged_handle_never_names_another_conversation(client):
    old = seed(client, session="same")
    raw_sql(client, "DELETE FROM conversations")  # what the purge does, in one statement
    new = seed(client, session="same")
    assert new != old
    assert client.get(f"/api/conversations/{old}").status_code == 404
    assert client.get(f"/api/conversations/{new}").status_code == 200


def test_search_is_not_read_as_a_reference(client):
    res = client.get("/api/conversations/search")
    assert res.status_code == 422


def test_a_read_does_not_wait_for_an_ingestion_write(client):
    a = seed(client, session="a")
    assert ids(client.get("/api/conversations")) == [a]  # token issued and touched before
    held, release = threading.Event(), threading.Event()

    def holder():
        conn = sqlite3.connect(client.app.state.settings.db_path, timeout=5,
                               isolation_level=None)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE conversations SET title = 'en cours'")
        held.set()
        release.wait(10)
        conn.execute("ROLLBACK")
        conn.close()

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    try:
        assert held.wait(5)
        started = time.monotonic()
        res = client.get(f"/api/conversations/{a}")
        assert time.monotonic() - started < 1.0
        assert res.status_code == 200 and res.json()["title"] is None
    finally:
        release.set()
        thread.join(5)
