"""Migration 0012 (native chat, ADR-027 PR 1): up from a populated 0011 database, the FTS5 index
and its triggers, the immutable body, the closed lists and shapes the database holds itself, the
keys, and down again. One outgoing message in progress per
thread (a partial unique index, M10) and the unique keys (M9)."""

import sqlite3
import uuid

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from chats_support import (
    add_message,
    add_thread,
    connect,
    counts,
    integrity,
    matches,
    names,
    populate_0011,
    version,
)
from migration_support import schema_diff
from sqlalchemy import event

from nexus import db as nexus_db
from nexus import fts_tables, migrate
from nexus.chats import models

CHAT_TABLES = ("chat_threads", "chat_messages")


def head(url: str) -> str:
    return ScriptDirectory.from_config(migrate.alembic_config(url)).get_current_head()


def marker() -> str:
    return "zq" + uuid.uuid4().hex


def conversation_fts_ok(path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO conversation_fts(conversation_fts) VALUES('integrity-check')")
        found = conn.execute(
            "SELECT rowid FROM conversation_fts WHERE conversation_fts MATCH 'pontlevis'"
        ).fetchall()
    assert found == [(1,)]


@pytest.fixture
def at_0011(settings):
    settings.data_dir.mkdir(parents=True)
    command.upgrade(migrate.alembic_config(settings.db_url), "0011")
    populate_0011(settings.db_path)
    return settings


@pytest.fixture
def at_head(at_0011):
    command.upgrade(migrate.alembic_config(at_0011.db_url), "head")
    return at_0011


def test_upgrading_a_populated_0011_database_keeps_every_row(at_0011):
    before = counts(at_0011.db_path)

    command.upgrade(migrate.alembic_config(at_0011.db_url), "head")

    assert counts(at_0011.db_path) == before == dict.fromkeys(before, 1)
    with sqlite3.connect(at_0011.db_path) as conn:
        for table in CHAT_TABLES:
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    assert version(at_0011.db_path) == head(at_0011.db_url) == "0012"
    conversation_fts_ok(at_0011.db_path)


def test_the_migrated_schema_matches_the_models_once_fts_is_filtered(at_head):
    assert schema_diff(at_head.db_url) == []

    unfiltered = schema_diff(at_head.db_url, filtered=False)
    assert {op for op, _table in unfiltered} == {"remove_table"}
    assert sorted(table.name for _op, table in unfiltered) == sorted(fts_tables.FTS_TABLES)
    assert len(unfiltered) == 10


def test_the_chat_fts_tables_are_exactly_the_filtered_names(at_head):
    assert names(at_head.db_path, "table", "chat_fts%") == models.FTS_TABLES
    assert len(models.FTS_TABLES) == 5


def test_the_fts_is_external_content_with_the_unicode61_tokenizer(at_head):
    with connect(at_head.db_path) as conn:
        (sql,) = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'chat_fts'").fetchone()
        message = add_message(conn, add_thread(conn), body="Échéance réunion")

        assert matches(conn, "echeance") == [message]
    for clause in ("content='chat_messages'", "content_rowid='id'",
                   "tokenize='unicode61 remove_diacritics 2'"):
        assert clause in sql


def test_the_triggers_index_inserts_and_keep_the_body_immutable(at_head):
    assert names(at_head.db_path, "trigger", "chat%") == {
        "chat_messages_ai", "chat_messages_ad", "chat_messages_body_immutable",
    }
    word = marker()
    conn = connect(at_head.db_path)
    try:
        message = add_message(conn, add_thread(conn), body=f"{word} alpha")
        assert matches(conn, word) == [message]

        with pytest.raises(sqlite3.IntegrityError, match="chat_body_immutable"):
            conn.execute("UPDATE chat_messages SET body = 'autre' WHERE id = ?", (message,))
        assert matches(conn, word) == [message] and matches(conn, "autre") == []
        assert conn.execute("SELECT body FROM chat_messages").fetchone() == (f"{word} alpha",)

        conn.execute("UPDATE chat_messages SET body = body WHERE id = ?", (message,))
        conn.execute(
            "UPDATE chat_messages SET state = 'submitting', submitted_at = created_at "
            "WHERE id = ?", (message,),
        )
        integrity(conn)
        assert matches(conn, word) == [message]
        conn.commit()
    finally:
        conn.close()


def test_deleting_a_thread_cascades_to_its_messages_and_the_fts(at_head):
    gone, kept = marker(), marker()
    conn = connect(at_head.db_path)
    try:
        thread = add_thread(conn)
        add_message(conn, thread, body=gone)
        add_message(conn, thread, body=f"{gone} suite", direction="in", hermes_row_id=4)
        other = add_thread(conn)
        survivor = add_message(conn, other, body=kept)

        conn.execute("DELETE FROM chat_threads WHERE id = ?", (thread,))

        assert matches(conn, gone) == []
        assert matches(conn, kept) == [survivor]
        assert conn.execute(
            "SELECT count(*) FROM chat_messages WHERE thread_id = ?", (thread,)
        ).fetchone() == (0,)
        integrity(conn)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.commit()
    finally:
        conn.close()


def test_ids_are_never_handed_out_again(at_head):
    with sqlite3.connect(at_head.db_path) as conn:
        for table in CHAT_TABLES:
            (sql,) = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = ?", (table,)
            ).fetchone()
            assert "AUTOINCREMENT" in sql
    conn = connect(at_head.db_path)
    try:
        add_thread(conn)
        top = add_thread(conn)
        conn.execute("DELETE FROM chat_threads WHERE id = ?", (top,))
        thread = add_thread(conn)
        assert (top, thread) == (2, 3)

        add_message(conn, thread, state="answered")
        top = add_message(conn, thread)
        conn.execute("DELETE FROM chat_messages WHERE id = ?", (top,))
        assert (top, add_message(conn, thread)) == (3, 4)  # the seeded task holds nx-chatmsg-1
        conn.commit()
    finally:
        conn.close()


def test_a_task_keeps_its_chat_reference_when_the_thread_goes(at_head):
    conn = connect(at_head.db_path)
    try:
        thread = add_thread(conn)
        assert add_message(conn, thread) == 2  # nx-chatmsg-1 is held by the seeded task
        conn.execute("DELETE FROM chat_threads WHERE id = ?", (thread,))
        assert conn.execute("SELECT origin_message_ref FROM tasks").fetchall() == [
            ("nx-chatmsg-1",)
        ]
        conn.commit()
    finally:
        conn.close()


def test_the_database_enforces_the_closed_lists(at_head):
    conn = connect(at_head.db_path)
    try:
        add_message(conn, add_thread(conn), direction="in")  # received
        for state in models.STATES:
            if state != "received":
                add_message(conn, add_thread(conn), state=state)  # one thread each
        thread = add_thread(conn)
        with pytest.raises(sqlite3.IntegrityError):
            add_message(conn, thread, state="sent")
        with pytest.raises(sqlite3.IntegrityError):
            add_message(conn, thread, direction="both", client_key=None, state="received")
        conn.commit()
    finally:
        conn.close()


def test_the_database_holds_the_body_bounds(at_head):
    conn = connect(at_head.db_path)
    try:
        thread = add_thread(conn)
        for body in ("a", "a" * 16000, "é" * 16000):
            add_message(conn, thread, body=body, direction="in")
        for body in ("", "a" * 16001, "a\x00" + "b" * 20000, "a\x00b"):
            with pytest.raises(sqlite3.IntegrityError):
                add_message(conn, thread, body=body, direction="in")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("bad", [
    {"direction": "in", "state": "queued", "client_key": None},
    {"direction": "in", "client_key": "k" * 16},
    {"direction": "in", "admission_id": "a1"},
    {"direction": "out", "state": "received"},
    {"direction": "out", "client_key": None},
    {"direction": "out", "in_reply_to": "self"},
    {"direction": "out", "truncated": 1},
    {"direction": "out", "client_key": "k" * 7},
    {"direction": "out", "client_key": "k" * 65},
    {"direction": "out", "admission_id": ""},
    {"direction": "out", "admission_id": "a" * 129},
])
def test_the_shape_of_each_direction_is_held_by_the_database(at_head, bad):
    conn = connect(at_head.db_path)
    try:
        thread = add_thread(conn)
        if bad.get("in_reply_to") == "self":
            bad = bad | {"in_reply_to": add_message(conn, thread, state="answered")}
        with pytest.raises(sqlite3.IntegrityError):
            add_message(conn, thread, **bad)
    finally:
        conn.close()


def test_the_key_and_admission_bounds_admit_their_limits(at_head):
    conn = connect(at_head.db_path)
    try:
        for client_key in ("k" * 8, "k" * 64):
            add_message(conn, add_thread(conn), client_key=client_key)
        for admission_id in ("a", "a" * 128):
            add_message(conn, add_thread(conn), state="admitted", admission_id=admission_id)
        conn.commit()
    finally:
        conn.close()


def test_the_foreign_keys_cascade_and_unlink(at_head):
    with sqlite3.connect(at_head.db_path) as conn:
        keys = {
            row[3]: (row[2], row[4], row[6])
            for row in conn.execute("PRAGMA foreign_key_list(chat_messages)")
        }
    assert keys == {
        "thread_id": ("chat_threads", "id", "CASCADE"),
        "in_reply_to": ("chat_messages", "id", "SET NULL"),
    }
    conn = connect(at_head.db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            add_message(conn, 999)
        thread = add_thread(conn)
        sent = add_message(conn, thread, state="answered")
        reply = add_message(conn, thread, direction="in", in_reply_to=sent)

        conn.execute("DELETE FROM chat_messages WHERE id = ?", (sent,))

        assert conn.execute(
            "SELECT in_reply_to FROM chat_messages WHERE id = ?", (reply,)
        ).fetchone() == (None,)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.commit()
    finally:
        conn.close()


def test_downgrade_removes_the_chat_and_keeps_the_rest(at_head):
    conn = connect(at_head.db_path)
    old_thread = add_thread(conn)
    old_message = add_message(conn, old_thread, body=marker())
    conn.commit()
    conn.close()
    before = counts(at_head.db_path)
    cfg = migrate.alembic_config(at_head.db_url)

    command.downgrade(cfg, "0011")

    assert names(at_head.db_path, "table", "chat%") == set()
    assert names(at_head.db_path, "trigger", "chat%") == set()
    assert names(at_head.db_path, "index", "%chat%") == set()
    assert counts(at_head.db_path) == before
    conversation_fts_ok(at_head.db_path)
    with sqlite3.connect(at_head.db_path) as conn:
        assert conn.execute("SELECT origin_message_ref FROM tasks").fetchall() == [
            ("nx-chatmsg-1",)
        ]
    assert version(at_head.db_path) == "0011"

    command.upgrade(cfg, "head")
    assert schema_diff(at_head.db_url) == []
    conn = connect(at_head.db_path)
    try:  # no id handed out before the downgrade, held by a task or not, is handed out again
        thread = add_thread(conn)
        assert thread > old_thread
        assert add_message(conn, thread) > old_message >= 2
        conn.commit()
    finally:
        conn.close()


def test_the_migration_fails_closed_without_fts5(at_0011, monkeypatch):
    real = nexus_db.make_engine

    def without_fts5(url, **kwargs):
        engine = real(url, **kwargs)

        @event.listens_for(engine, "before_cursor_execute", retval=True)
        def _rewrite(_conn, _cursor, statement, parameters, _context, _many):
            return statement.replace("USING fts5(", "USING nexus_absent_module("), parameters

        return engine

    monkeypatch.setattr(nexus_db, "make_engine", without_fts5)

    with pytest.raises(RuntimeError) as exc:
        command.upgrade(migrate.alembic_config(at_0011.db_url), "head")

    assert str(exc.value) == "SQLite sans FTS5"
    assert version(at_0011.db_path) == "0011"
    assert names(at_0011.db_path, "table", "chat%") == set()


def test_an_empty_database_migrates_to_head(settings):
    settings.data_dir.mkdir(parents=True)

    migrate.upgrade(settings.db_url)

    assert names(settings.db_path, "table", "chat%") == {*CHAT_TABLES, *models.FTS_TABLES}
    command.check(migrate.alembic_config(settings.db_url))  # raises on any drift


# One outgoing message in progress per thread (M10) and the unique keys (M9).

@pytest.fixture
def conn(settings):
    settings.data_dir.mkdir(parents=True)
    migrate.upgrade(settings.db_url)
    conn = connect(settings.db_path)
    yield conn
    conn.close()


@pytest.mark.parametrize("pending", models.PENDING)
def test_a_second_pending_message_in_a_thread_is_refused(conn, pending):
    thread = add_thread(conn)
    add_message(conn, thread, state=pending)
    for other in models.PENDING:
        with pytest.raises(sqlite3.IntegrityError):
            add_message(conn, thread, state=other)


def test_final_states_incoming_messages_and_other_threads_do_not_count(conn):
    thread = add_thread(conn)
    add_message(conn, thread)  # queued
    for state in models.FINAL:
        if state != "received":
            add_message(conn, thread, state=state)
    add_message(conn, thread, direction="in")
    add_message(conn, thread, direction="in")
    add_message(conn, add_thread(conn), state="submitting")
    conn.commit()


def test_abandoning_an_unknown_message_frees_the_thread(conn):
    thread = add_thread(conn)
    unknown = add_message(conn, thread, state="unknown")
    conn.execute("UPDATE chat_messages SET state = 'abandoned' WHERE id = ?", (unknown,))
    add_message(conn, thread)
    conn.commit()


def test_retrying_a_failed_message_is_refused_while_another_is_pending(conn):
    thread = add_thread(conn)
    failed = add_message(conn, thread, state="failed")
    add_message(conn, thread)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE chat_messages SET state = 'queued' WHERE id = ?", (failed,))


def test_the_frozen_copy_of_the_migration_follows_the_model(conn):
    (sql,) = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'uq_chat_messages_one_pending'"
    ).fetchone()
    in_list = ", ".join(f"'{s}'" for s in models.PENDING)
    assert "UNIQUE INDEX" in sql and "(thread_id)" in sql
    assert sql.endswith(f"WHERE direction = 'out' AND state IN ({in_list})")
    assert models.PENDING_WHERE == f"direction = 'out' AND state IN ({in_list})"


def test_the_client_key_is_unique_within_a_thread(conn):
    first, second = add_thread(conn), add_thread(conn)
    add_message(conn, first, client_key="k" * 16, state="answered")
    with pytest.raises(sqlite3.IntegrityError):
        add_message(conn, first, client_key="k" * 16, state="failed")
    add_message(conn, second, client_key="k" * 16, state="answered")
    add_message(conn, first, direction="in")
    add_message(conn, first, direction="in")  # several NULL keys


def test_a_hermes_row_is_read_once_per_thread_whatever_its_direction(conn):
    first, second = add_thread(conn), add_thread(conn)
    add_message(conn, first, state="answered", hermes_row_id=7)
    with pytest.raises(sqlite3.IntegrityError):
        add_message(conn, first, direction="in", hermes_row_id=7)
    with pytest.raises(sqlite3.IntegrityError):
        add_message(conn, first, state="failed", hermes_row_id=7)
    add_message(conn, second, direction="in", hermes_row_id=7)
    add_message(conn, first, direction="in")
    add_message(conn, first, direction="in")  # several NULL rows


def test_a_hermes_session_belongs_to_one_thread(conn):
    add_thread(conn, hermes_session_id="20261207_090000_a1b2c3")
    with pytest.raises(sqlite3.IntegrityError):
        add_thread(conn, hermes_session_id="20261207_090000_a1b2c3")
    add_thread(conn)
    add_thread(conn)  # several NULL sessions
