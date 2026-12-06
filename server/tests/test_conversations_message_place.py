"""`GET /api/conversations/messages/{msg_ref}` (ADR-025 D12, PR 7 T9) and the stable reference
of each message (`external_ref`, T12): the place of a message, never its body."""

import pytest
from conversations_api_support import (
    detail,
    enabled_settings,
    message_ids,
    raw_sql,
    seed,
    uuid_of,
    without_roots,
)

NOT_FOUND = {"code": "not_found", "message": "message introuvable"}


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path)


def place(client, msg_ref, **kwargs):
    return client.get(f"/api/conversations/messages/{msg_ref}", **kwargs)


def test_loic_reads_the_place_of_a_message(client):
    session = uuid_of(1)
    ref = seed(client, session=session, bodies=[f"corps {i}" for i in range(5)],
               ids=[uuid_of(100 + i) for i in range(5)])
    ids = message_ids(client, ref)
    res = place(client, f"nx-msg-{ids[2]}")
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"message", "conversation", "thread_cursor", "external_ref", "source",
                         "measured_at"}
    assert body["message"] == f"nx-msg-{ids[2]}" and body["conversation"] == ref
    assert body["external_ref"] == f"claude-session:{session}/{uuid_of(102)}"
    assert body["source"] == "claude-code" and body["measured_at"]
    assert "corps" not in res.text
    page = client.get(f"/api/conversations/{ref}/messages",
                      params={"after": body["thread_cursor"], "limit": 2}).json()
    assert [m["id"] for m in page["messages"]] == [f"nx-msg-{ids[2]}", f"nx-msg-{ids[3]}"]


@pytest.mark.parametrize("msg_ref", ["nx-msg-x", "nx-msg-" + "1" * 13, "nx-msg-²", "nx-msg-",
                                     "nx-msg-999999", "messages", "nx-conv-1", "NX-MSG-1"])
def test_a_wrong_or_absent_handle_is_the_same_404(client, msg_ref):
    seed(client)
    res = place(client, msg_ref)
    assert res.status_code == 404 and detail(res) == NOT_FOUND


def test_a_purged_message_or_a_hidden_source_is_the_same_404(client):
    ref = seed(client, bodies=["a", "b"])
    first, second = message_ids(client, ref)
    raw_sql(client, "DELETE FROM conversation_messages WHERE id = :m", m=first)
    res = place(client, f"nx-msg-{first}")
    assert res.status_code == 404 and detail(res) == NOT_FOUND
    assert place(client, f"nx-msg-{second}").status_code == 200
    without_roots(client)
    res = place(client, f"nx-msg-{second}")
    assert res.status_code == 404 and detail(res) == NOT_FOUND


def test_an_agent_is_refused_before_any_read(client):
    ref = seed(client)
    [message] = message_ids(client, ref)
    for msg_ref in (f"nx-msg-{message}", "nx-msg-x", "nx-msg-999999"):
        res = place(client, msg_ref, headers=client.headers_for("helios"))
        assert res.status_code == 403 and detail(res)["code"] == "human_only"


def test_external_ref_of_the_messages(client):
    session = uuid_of(7)
    real = seed(client, session=session, ids=[uuid_of(70)])
    fake = seed(client, session="s1", bodies=["x"])
    [message] = client.get(f"/api/conversations/{real}/messages").json()["messages"]
    assert message["external_ref"] == f"claude-session:{session}/{uuid_of(70)}"
    [message] = client.get(f"/api/conversations/{fake}/messages").json()["messages"]
    assert message["external_ref"] is None


def test_codex_ordinal_zero_has_a_reference(client):
    session = uuid_of(8)
    ref = seed(client, source="codex", session=session, ids=["0"])
    [message] = client.get(f"/api/conversations/{ref}/messages").json()["messages"]
    assert message["external_ref"] == f"codex-session:{session}/0"
    body = place(client, message["id"]).json()
    assert body["external_ref"] == f"codex-session:{session}/0" and body["source"] == "codex"
