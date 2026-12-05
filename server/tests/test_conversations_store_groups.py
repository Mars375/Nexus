"""`store.write_groups`: several sessions and the cursor in one transaction (plan PR 6 §6)."""

from datetime import timedelta

import pytest
from claude_sessions_support import NOW, migrated
from sqlalchemy.exc import OperationalError

from nexus.conversations import store
from nexus.conversations.masking import make_message
from nexus.conversations.state import CursorWrite, SessionMeta


@pytest.fixture
def db(tmp_path):
    database = migrated(tmp_path)
    yield database
    database.engine.dispose()


def msg(i: int, role: str = "user"):
    return make_message(external_id=str(i), role=role, author="unknown",
                        at=NOW - timedelta(minutes=100 - i), text=f"message {i}")


def cursor(last: int, window_from: int) -> CursorWrite:
    return CursorWrite("state.db", "1:2", 10, 20, 0, "d" * 64, None, "ok",
                       last_row_id=last, window_from_id=window_from)


def groups():
    return [
        ("20261105_143001_000001", SessionMeta(title="Un", title_kind="custom", workspace="F:\\a",
                                               channel="cli"), [msg(1), msg(3)]),
        ("20261105_143002_000002", SessionMeta(channel="cli"), [msg(2)]),
    ]


def test_two_sessions_and_the_cursor_are_written_together(db):
    store.write_groups(db.factory, source="hermes", groups=groups(), cursor=cursor(3, 1), now=NOW)

    assert db.rows("SELECT external_id, channel, title, workspace, message_count FROM "
                   "conversations ORDER BY external_id") == [
        ("20261105_143001_000001", "cli", "Un", "F:\\a", 2),
        ("20261105_143002_000002", "cli", None, None, 1)]
    assert db.rows("SELECT source, path_key, file_id, head_sha256, last_row_id, window_from_id, "
                   "covered_since, state FROM conversation_cursors") == [
        ("hermes", "state.db", "1:2", "d" * 64, 3, 1, None, "ok")]


def test_a_second_write_is_idempotent_and_moves_the_cursor(db):
    store.write_groups(db.factory, source="hermes", groups=groups(), cursor=cursor(3, 1), now=NOW)
    store.write_groups(db.factory, source="hermes", groups=groups(), cursor=cursor(9, 1), now=NOW)

    assert db.scalar("SELECT count(*) FROM conversation_messages") == 3
    assert db.rows("SELECT last_row_id FROM conversation_cursors") == [(9,)]


def test_an_empty_batch_moves_the_cursor_alone(db):
    store.write_groups(db.factory, source="hermes", groups=[], cursor=cursor(50, 51), now=NOW)

    assert db.scalar("SELECT count(*) FROM conversations") == 0
    assert db.rows("SELECT last_row_id, window_from_id FROM conversation_cursors") == [(50, 51)]


def test_an_error_on_the_second_group_leaves_nothing(db, monkeypatch):
    real = store._write_conversation
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OperationalError("INSERT", {}, Exception("disk I/O error"))
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "_write_conversation", failing)
    with pytest.raises(OperationalError):
        store.write_groups(db.factory, source="hermes", groups=groups(), cursor=cursor(3, 1),
                           now=NOW)

    assert db.scalar("SELECT count(*) FROM conversations") == 0
    assert db.scalar("SELECT count(*) FROM conversation_messages") == 0
    assert db.scalar("SELECT count(*) FROM conversation_cursors") == 0


def test_a_file_cursor_keeps_null_hermes_columns(db):
    file_cursor = CursorWrite("a/b.jsonl", "1:2", 10, 20, 5, "e" * 64, NOW, "ok")

    store.write_batch(db.factory, source="claude-code", external_id="s", session_meta=None,
                      messages=[msg(1)], cursor=file_cursor, now=NOW)

    assert db.rows("SELECT last_row_id, window_from_id FROM conversation_cursors") == [
        (None, None)]
