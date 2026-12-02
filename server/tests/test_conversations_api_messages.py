"""`GET /api/conversations/{ref}/messages` (ADR-025, PR 4; O5): the thread opens at its end,
`before` climbs back, `after` follows new messages, `thread_cursor` opens on a search hit."""

from datetime import timedelta

import pytest
from conversations_api_support import (
    T0,
    detail,
    enabled_settings,
    message_ids,
    raw_sql,
    seed,
)

from nexus.conversations import queries


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path)


def page(client, ref, **params):
    res = client.get(f"/api/conversations/{ref}/messages", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def bodies(body) -> list[str]:
    return [m["body"] for m in body["messages"]]


def test_without_cursor_the_last_messages_in_order(client):
    ref = seed(client, bodies=[f"m {i}" for i in range(10)])
    body = page(client, ref, limit=4)
    assert bodies(body) == ["m 6", "m 7", "m 8", "m 9"]
    assert (body["more_before"], body["more_after"]) == (True, False)
    assert body["conversation"]["id"] == ref and body["conversation"]["message_count"] == 10
    first = body["messages"][0]
    assert first["id"].startswith("nx-msg-") and first["conversation"] == ref
    assert first["source"] == "claude-code" and first["measured_at"]


def test_before_climbs_to_the_start_then_after_follows(client):
    ref = seed(client, bodies=[f"m {i}" for i in range(10)])
    seen, body = [], page(client, ref, limit=3)
    seen = bodies(body) + seen
    while body["more_before"]:
        body = page(client, ref, limit=3, before=body["messages"][0]["cursor"])
        seen = bodies(body) + seen
    assert seen == [f"m {i}" for i in range(10)]
    assert body["more_after"] is True
    last = page(client, ref, limit=3)["messages"][-1]["cursor"]
    empty = page(client, ref, after=last)
    assert empty["messages"] == [] and empty["more_before"] is True
    seed(client, bodies=["nouveau"], start=T0 + timedelta(hours=1), first=100)
    after = page(client, ref, after=last)
    assert bodies(after) == ["nouveau"] and after["conversation"]["message_count"] == 11


def test_after_and_before_together_conflict(client):
    ref = seed(client, bodies=["a", "b"])
    cursor = page(client, ref)["messages"][0]["cursor"]
    res = client.get(f"/api/conversations/{ref}/messages",
                     params={"after": cursor, "before": cursor})
    assert res.status_code == 422 and detail(res)["code"] == "cursor_conflict"


@pytest.mark.parametrize("cursor", ["c1.2026-11-27T12:00:00+00:00.1", "m1.x.1", "m1"])
def test_a_list_cursor_or_a_bad_one_is_refused(client, cursor):
    ref = seed(client)
    for name in ("after", "before"):
        res = client.get(f"/api/conversations/{ref}/messages", params={name: cursor})
        assert res.status_code == 422 and detail(res)["code"] == "invalid_cursor"
        assert detail(res)["message"].startswith(name)


def test_same_instant_messages_are_ordered_by_id_and_never_lost(client):
    ref = seed(client, bodies=[f"m {i}" for i in range(7)], at=[T0] * 7)
    seen, body = [], page(client, ref, limit=2)
    seen = bodies(body)
    while body["more_before"]:
        body = page(client, ref, limit=2, before=body["messages"][0]["cursor"])
        seen = bodies(body) + seen
    assert seen == [f"m {i}" for i in range(7)]


def test_the_thread_cursor_of_a_hit_opens_on_that_message(client):
    ref = seed(client, bodies=["avant", "cible", "après"], at=[T0, T0, T0])
    seed(client, session="other", bodies=["autre cible"])
    hits = client.get("/api/conversations/search", params={"q": "cible"}).json()["hits"]
    hit = next(h for h in hits if h["conversation"] == ref)
    body = page(client, ref, after=hit["thread_cursor"], limit=2)
    assert bodies(body) == ["cible", "après"] and body["more_before"] is True


def test_another_conversations_cursor_only_moves_the_page(client):
    a = seed(client, session="a", bodies=["a1", "a2"])
    b = seed(client, session="b", bodies=["b1"], start=T0 + timedelta(minutes=5))
    cursor = page(client, b)["messages"][0]["cursor"]
    assert all(m["conversation"] == a for m in page(client, a, before=cursor)["messages"])


def test_a_hidden_or_purged_conversation_is_404(client):
    ref = seed(client)
    raw_sql(client, "DELETE FROM conversations")
    res = client.get(f"/api/conversations/{ref}/messages")
    assert res.status_code == 404 and detail(res)["message"] == "conversation introuvable"


def test_a_purge_between_the_two_reads_gives_an_empty_page(client, monkeypatch):
    ref = seed(client, bodies=["a", "b"])
    real = queries.message_page

    def purged_first(session, *args, **kwargs):
        raw_sql(client, "DELETE FROM conversations")
        return real(session, *args, **kwargs)

    monkeypatch.setattr(queries, "message_page", purged_first)
    body = page(client, ref)
    assert body["conversation"]["id"] == ref and body["messages"] == []
    monkeypatch.setattr(queries, "message_page", real)
    assert client.get(f"/api/conversations/{ref}/messages").status_code == 404


def test_a_long_body_comes_back_whole_with_its_flags(client):
    long = "mot " * 5000
    ref = seed(client, bodies=[long, "token ghp_" + "A" * 36])
    messages = page(client, ref)["messages"]
    assert len(messages[0]["body"]) == 16000 and messages[0]["truncated"] is True
    assert messages[1]["redacted"] is True and "ghp_" not in messages[1]["body"]
    assert len(message_ids(client, ref)) == 2


@pytest.mark.parametrize("limit", ["0", "201", "true"])
def test_limit_bounds(client, limit):
    ref = seed(client)
    assert client.get(f"/api/conversations/{ref}/messages",
                      params={"limit": limit}).status_code == 422
