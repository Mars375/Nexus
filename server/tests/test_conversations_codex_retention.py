"""Codex rows under the purge and the loop (spec §6.6; plan PR 3 §3.4, §5): retention, a disabled
or refused source, gone sessions, confinement of a whole tick, and secrets on disk. The rollouts
are invented under `tmp_path`; secrets are built at runtime."""

import logging
import threading
from datetime import timedelta

import pytest
from claude_sessions_support import (
    NOW,
    ghp,
    marker,
    migrated,
    raw_bytes,
    touch,
    user,
    write_session,
)
from codex_sessions_support import (
    exchange,
    item,
    message,
    new_session,
    other,
    rollout_path,
    session_meta,
)
from codex_sessions_support import write_rollout as write
from conversations_support import fake_codex_home, norm, recording, under

from nexus.conversations import ingest, ingest_codex, retention
from nexus.conversations.loop import Conversations

EARLY = NOW - timedelta(days=20)


@pytest.fixture
def db(tmp_path):
    database = migrated(tmp_path)
    yield database
    database.engine.dispose()


@pytest.fixture
def root(tmp_path):
    path = tmp_path / ".codex" / "sessions"
    path.mkdir(parents=True)
    return path


def conversations(db, **settings) -> Conversations:
    return Conversations(db.factory, db.with_settings(**settings))


def count(db, table="conversation_messages") -> int:
    return db.scalar(f"SELECT count(*) FROM {table}")


def aged(root, days_old: list[int], *, mtime=EARLY - timedelta(hours=1)):
    session = new_session()
    lines = [message(i + 1, "user", [f"message {i}"], at=NOW - timedelta(days=d, seconds=i))
             for i, d in enumerate(days_old)]
    return write(root, [session_meta(session), *lines], session=session, mtime=mtime)


def test_messages_past_the_retention_are_deleted_and_covered_since_moves(db, root):
    aged(root, [40, 10, 40])
    conversations(db, conv_codex_root=root).tick(EARLY)
    assert count(db) == 3

    conversations(db, conv_codex_root=root).tick(NOW)

    assert count(db) == 1 and db.scalar("SELECT message_count FROM conversations") == 1
    threshold = (NOW - timedelta(days=31)).isoformat()
    assert db.scalar("SELECT covered_since FROM conversation_cursors") == threshold


def test_a_disabled_codex_is_emptied_and_read_again_once_enabled(db, root):
    write(root, [session_meta(new_session()), *exchange(4)])
    conversations(db, conv_codex_root=root).tick(NOW)
    assert count(db) == 4

    conversations(db).tick(NOW)
    assert count(db) == 0 and count(db, "conversation_cursors") == 0

    conversations(db, conv_codex_root=root).tick(NOW)
    assert count(db) == 4


def test_a_set_but_refused_codex_root_is_never_purged(db, root):
    write(root, [session_meta(new_session()), *exchange(4)])
    conversations(db, conv_codex_root=root).tick(NOW)
    root.rename(root.with_name("sessions-old"))

    conv = conversations(db, conv_codex_root=root)
    conv.tick(NOW)

    assert conv.state.status["codex"].state == "unavailable"
    assert count(db) == 4 and count(db, "conversation_cursors") == 1


def test_a_codex_session_gone_for_24_hours_is_deleted(db, root):
    path = write(root, [session_meta(new_session()), *exchange(2)])
    conv = conversations(db, conv_codex_root=root)
    conv.tick(NOW)
    path.unlink()
    for hours in (1, 2, 27):
        conv.state.last_purge_at = None
        conv.tick(NOW + timedelta(hours=hours))

    assert count(db, "conversations") == 0 and count(db, "conversation_cursors") == 0


def test_a_gone_session_is_kept_while_codex_is_not_listed_in_full(db, root):
    path = write(root, [session_meta(new_session()), *exchange(2)])
    conv = conversations(db, conv_codex_root=root)
    conv.tick(NOW)
    path.unlink()
    for hours in (1, 2):
        conv.tick(NOW + timedelta(hours=hours))
    with db.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE conversations SET missing_since = ?",
                             ((NOW - timedelta(hours=30)).isoformat(),))
    conv.state.listed.pop("codex")  # this pass did not list Codex in full

    retention.purge(db.factory, now=NOW + timedelta(hours=3), retention_days=31,
                    disabled=frozenset(), state=conv.state, stopping=threading.Event())

    assert count(db, "conversations") == 1


def test_a_recent_rollout_is_not_opened_by_a_tick(db, root):
    path = write(root, [session_meta(new_session()), *exchange(2)],
                 mtime=NOW - timedelta(minutes=5))

    conv = conversations(db, conv_codex_root=root)
    with recording() as events:
        conv.tick(NOW)

    assert not under(events, path) and conv.state.status["codex"].codes["recent"] == 1


def test_a_stop_during_the_claude_pass_never_starts_the_codex_pass(db, root, tmp_path,
                                                                    monkeypatch):
    claude = tmp_path / ".claude" / "projects"
    write_session(claude, [user("bonjour")])
    write(root, [session_meta(new_session()), *exchange(2)])
    conv = conversations(db, conv_claude_root=claude, conv_codex_root=root)
    real = ingest.claude_pass

    def then_stop(*args, **kwargs):
        status = real(*args, **kwargs)
        conv.stopping.set()
        return status

    monkeypatch.setattr(ingest, "claude_pass", then_stop)
    called = []
    monkeypatch.setattr(ingest_codex, "codex_pass", lambda *a, **k: called.append(1))
    conv.tick(NOW)

    assert not called and "codex" not in conv.state.status


def test_a_tick_opens_and_lists_nothing_outside_the_admitted_rollouts(db, tmp_path):
    tree = fake_codex_home(tmp_path)
    admitted = tree.root / tree.rollouts[0]
    session = new_session()
    write(tree.root, [session_meta(session), *exchange(2)], session=session)
    admitted_too = rollout_path(tree.root, session)

    with recording() as events:
        conversations(db, conv_codex_root=tree.root).tick(NOW)

    opened = {path for event, path in under(events, tree.home) if event == "open"}
    assert opened <= {norm(admitted), norm(admitted_too)}
    assert not [e for e in under(events, tree.home) if norm(tree.home) == e[1]]
    assert count(db) == 2


def test_no_secret_nor_forbidden_field_reaches_the_disk_or_the_logs(db, root, caplog):
    secret = ghp()
    marks = [marker() for _ in range(6)]
    session = new_session()
    lines = [
        session_meta(session, cwd=f"F:\\Projet\\{secret}", base_instructions=marks[0],
                     git={"branch": marks[1]}, creator_account_id=marks[2]),
        other(1, "turn_context", model=marks[3]),
        message(2, "user", [f"jeton {secret[:18]}", f"{secret[18:]} fin"]),
        message(3, "user", [f"<environment_context> {secret}", "question"]),
        message(4, "assistant", [f"réponse {secret}"]),
        item(5, "function_call_output", output=marks[4]),
        other(6, "event_msg", type="agent_message", message=marks[5]),
    ]
    write(root, lines, session=session)
    write(root / "x", [], raw=b"not zstd at all")  # never listed: wrong place
    write(root, [], raw=b"\x28\xb5\x2f\xfd" + b"garbage" * 20)  # a zstd error

    with caplog.at_level(logging.DEBUG, logger="nexus"):
        conversations(db, conv_codex_root=root).tick(NOW)

    data = raw_bytes(db.path)
    assert count(db) == 3
    for needle in (secret, secret[:18], secret[18:], *marks):
        assert needle.encode() not in data
        assert needle not in caplog.text
    assert str(root) not in caplog.text and session not in caplog.text
    assert not db.rows("SELECT id FROM conversation_messages WHERE body LIKE 'ghp_%'")


def test_a_wider_retention_after_a_purge_brings_codex_messages_back(db, root):
    aged(root, [40, 10, 40])
    conversations(db, conv_codex_root=root).tick(EARLY)
    conversations(db, conv_codex_root=root).tick(NOW)
    assert count(db) == 1

    conversations(db, conv_codex_root=root, conv_retention_days=45,
                  conv_since_days=45).tick(NOW)

    assert count(db) == 3


def test_a_stale_zst_cursor_is_dropped_then_read_again_from_zero_without_duplicates(db, root):
    path = write(root, [session_meta(new_session()), *exchange(4)])
    conv = conversations(db, conv_codex_root=root)
    conv.tick(NOW)
    saved = path.read_bytes()
    path.unlink()
    conv.tick(NOW + timedelta(minutes=1))  # a complete listing without the file
    assert conv.state.listed["codex"] == frozenset()

    result = retention.purge(db.factory, now=NOW + timedelta(hours=25), retention_days=31,
                             disabled=frozenset(), state=conv.state,
                             stopping=threading.Event())

    assert result.complete and count(db, "conversation_cursors") == 0 and count(db) == 4
    path.write_bytes(saved)
    touch(path, NOW - timedelta(hours=1))
    conv.tick(NOW + timedelta(hours=26))
    assert conv.state.status["codex"].reads_from_zero == 1
    assert count(db) == 4 and count(db, "conversations") == 1
    assert db.scalar("SELECT state FROM conversation_cursors") == "ok"
