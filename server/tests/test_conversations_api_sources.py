"""`GET /api/conversation-sources` (ADR-025, PR 4; O2): one entry per source, fixed codes and
labels, counts from the index, the three numeric settings; never a path."""

import threading
from dataclasses import replace
from datetime import timedelta

import pytest
from claude_sessions_support import NOW, encode, migrated, user, write_session
from codex_sessions_support import exchange, session_meta, write_rollout
from conversations_api_support import enabled_settings, seed
from conversations_support import fake_secret
from hermes_db_support import HermesDb

from nexus.conversations import ingest, ingest_codex, ingest_hermes, sources_view
from nexus.conversations.cursor_rules import Policy
from nexus.conversations.state import ProcessState, SourceStatus


def sources(client) -> dict[str, dict]:
    res = client.get("/api/conversation-sources")
    assert res.status_code == 200, res.text
    body = res.json()
    assert [s["source"] for s in body["sources"]] == ["claude-code", "codex", "hermes"]
    return {s["source"]: s | {"_page": body} for s in body["sources"]}


def status_of(client) -> dict:
    return client.app.state.conversations.state.status


def test_no_setting_means_three_disabled_sources(client):
    found = sources(client)
    for name in ("claude-code", "codex", "hermes"):
        assert (found[name]["enabled"], found[name]["state"]) == (False, "disabled")
        assert found[name]["code"] is None and found[name]["conversations"] == 0
        assert found[name]["measured_at"]


@pytest.fixture
def enabled(tmp_path):
    return enabled_settings(tmp_path)


def test_set_but_not_yet_read_is_pending(enabled, tmp_path):
    from conftest import ActorClient, tailscale_json

    from nexus.app import create_app

    with ActorClient(create_app(enabled, nodes_runner=tailscale_json)) as client:
        found = sources(client)
        assert (found["claude-code"]["enabled"], found["claude-code"]["state"]) == (True,
                                                                                    "pending")
        assert found["codex"]["state"] == "pending" and found["claude-code"]["last_pass_at"] is None
        page = found["codex"]["_page"]
        assert (page["window_days"], page["retention_days"], page["poll_seconds"]) == (31, 31, 60)


def app_with(tmp_path, **settings):
    from conftest import ActorClient, tailscale_json

    from nexus.app import create_app

    return ActorClient(create_app(enabled_settings(tmp_path, **settings),
                                  nodes_runner=tailscale_json))


def test_a_badly_named_root_is_unavailable_without_its_path(tmp_path):
    wrong = tmp_path / "zqracine-secrete"
    wrong.mkdir()
    settings = enabled_settings(tmp_path, conv_poll_seconds=120)
    settings = replace(settings, conv_claude_root=wrong, conv_codex_root=None)
    from conftest import ActorClient, tailscale_json

    from nexus.app import create_app

    with ActorClient(create_app(settings, nodes_runner=tailscale_json)) as client:
        client.app.state.conversations.tick(NOW)
        res = client.get("/api/conversation-sources")
        claude = sources(client)["claude-code"]
        assert (claude["state"], claude["code"]) == ("unavailable", "root_badly_named")
        assert claude["message"].startswith("racine de conversations refusée")
        assert claude["_page"]["poll_seconds"] == 120
        for leak in ("zqracine", str(tmp_path), tmp_path.name, "\\\\", ":/"):
            assert leak not in res.text, leak


@pytest.mark.parametrize(("state", "code"), [("partial", None), ("interrupted", "db_busy"),
                                             ("degraded", None), ("ok", None)])
def test_states_from_the_code_are_shown_as_they_are(tmp_path, state, code):
    with app_with(tmp_path) as client:
        status_of(client)["codex"] = SourceStatus(state=state, code=code, last_pass_at=NOW,
                                                  files_read=3, messages_written=7)
        found = sources(client)["codex"]
        assert (found["state"], found["code"], found["files_read"]) == (state, code, 3)
        assert found["last_pass_at"] and found["measured_at"] == found["last_pass_at"]
        assert (found["message"] is None) == (code is None)


def test_a_hermes_setting_shows_the_source_pending_then_read(tmp_path):
    base = HermesDb(tmp_path)
    session = base.session()
    base.message(session, "user", "question", NOW - timedelta(hours=1))
    base.message(session, "assistant", "réponse", NOW - timedelta(minutes=59))
    try:
        with app_with(tmp_path, conv_hermes_db=base.path) as client:
            hermes = sources(client)["hermes"]
            assert (hermes["enabled"], hermes["state"], hermes["code"]) == (True, "pending",
                                                                            None)
            client.app.state.conversations.tick(NOW)
            res = client.get("/api/conversation-sources")
            hermes = sources(client)["hermes"]
            assert (hermes["state"], hermes["code"]) == ("ok", None)
            assert (hermes["conversations"], hermes["messages"]) == (1, 2)
            assert (hermes["files_read"], hermes["messages_written"]) == (1, 2)
            for leak in (str(tmp_path), tmp_path.name, "state.db", session):
                assert leak not in res.text, leak
    finally:
        base.release()


def test_an_incompatible_hermes_is_shown_as_it_is(tmp_path):
    with app_with(tmp_path, conv_hermes_db=tmp_path / "hermes" / "state.db") as client:
        status_of(client)["hermes"] = SourceStatus(state="incompatible", code="schema_columns",
                                                   last_pass_at=NOW)
        hermes = sources(client)["hermes"]
        assert (hermes["state"], hermes["code"]) == ("incompatible", "schema_columns")
        assert hermes["message"].startswith("base Hermes incompatible")


def test_the_reader_not_shipped_code_is_gone():
    assert "reader_not_shipped" not in sources_view.KNOWN_CODES
    assert "reader_not_shipped" not in sources_view.MESSAGES
    assert set(ingest_hermes.CODES) <= sources_view.KNOWN_CODES
    for code in ("hermes_idle", "companion_refused", "hermes_open", "schema_columns",
                 "hermes_busy", "hermes_error"):
        assert sources_view.MESSAGES[code], code


def test_unknown_codes_fold_into_other(tmp_path):
    with app_with(tmp_path) as client:
        status_of(client)["claude-code"] = SourceStatus(
            state="interrupted", code="x/y", last_pass_at=NOW)
        status_of(client)["claude-code"].codes.update({"json": 2, "x/y": 1, "C:\\z": 4})
        found = sources(client)["claude-code"]
        assert found["codes"] == {"json": 2, "other": 5}
        assert found["code"] == "other"


def test_counts_per_source(tmp_path):
    with app_with(tmp_path) as client:
        seed(client, session="a", bodies=["1", "2", "3"])
        seed(client, session="b", bodies=["1"])
        seed(client, session="c", source="codex", bodies=["1", "2"])
        found = sources(client)
        assert (found["claude-code"]["conversations"], found["claude-code"]["messages"]) == (2, 4)
        assert (found["codex"]["conversations"], found["codex"]["messages"]) == (1, 2)
        assert found["hermes"]["conversations"] == 0


def test_real_passes_only_produce_known_codes(tmp_path):
    """Drift guard: every bad line the readers know, through a real pass of each."""
    db = migrated(tmp_path)
    try:
        claude_root = tmp_path / "c" / "projects"
        bad = [b"\xff\xfe", b"{not json", b"[1]", encode({"type": "user"}),
               user("x", isSidechain=True), user("x", isMeta=True), user("x", origin={"kind": 1}),
               user([{"type": "tool_result", "content": "x"}]),
               user("vieux", at=NOW - timedelta(days=400)), user("   "),
               encode({"type": "user", "pad": "x" * (2 << 20)}),
               user("ok " + fake_secret())]
        write_session(claude_root, bad, session="00000000-0000-4000-8000-000000000001")
        write_session(claude_root, [user("autre", sessionId="ailleurs")])
        policy = Policy.at(NOW, since_days=31, retention_days=31)
        state = ProcessState()
        claude = ingest.claude_pass(db.factory, claude_root, policy, stopping=threading.Event(),
                                    state=state, now=NOW)
        codex_root = tmp_path / "x" / "sessions"
        sid = "11111111-1111-4111-8111-111111111111"
        write_rollout(codex_root, [session_meta(sid), b"\xff\n", b"{bad\n", *exchange(3),
                                   {"type": "response_item", "ordinal": 9, "timestamp": "x"}],
                      session=sid)
        write_rollout(codex_root, [], raw=b"not zstd at all")
        recent = "22222222-2222-4222-8222-222222222222"
        write_rollout(codex_root, [session_meta(recent)], session=recent, mtime=NOW)
        codex_policy = Policy.at(NOW, since_days=31, retention_days=31,
                                 quiet_seconds=ingest_codex.QUIET_SECONDS)
        codex = ingest_codex.codex_pass(db.factory, codex_root, codex_policy,
                                        stopping=threading.Event(), state=state, now=NOW)
        seen = set(claude.codes) | set(codex.codes)
        assert len(seen) >= 6, seen
        assert seen <= sources_view.KNOWN_CODES, seen - sources_view.KNOWN_CODES
        assert set(ingest.CODES) | set(ingest_codex.CODES) <= sources_view.KNOWN_CODES
    finally:
        db.engine.dispose()
