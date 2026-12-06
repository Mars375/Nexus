"""Migration 0011 (tasks.origin_message_id, tasks.origin_message_ref; ADR-025 D12): up from a
populated 0010 database, the real foreign key and its SET NULL, down and up again."""

import sqlite3

import pytest
from alembic import command
from migration_support import schema_diff

from nexus import migrate

TS = "2026-12-06T09:00:00+00:00"
TABLES = ("tasks", "task_history", "conversations", "conversation_messages")
REF = "claude-session:0b6c7f1e-2a4d-4c3b-9e8f-1a2b3c4d5e6f/1c6c7f1e-2a4d-4c3b-9e8f-1a2b3c4d5e6f"


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def counts(path) -> dict[str, int]:
    with sqlite3.connect(path) as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}


def columns(path) -> dict[str, tuple]:
    with sqlite3.connect(path) as conn:
        return {r[1]: r for r in conn.execute("PRAGMA table_info(tasks)")}


def indexes(path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute("PRAGMA index_list(tasks)")}


def add_message(conn, external_id: str) -> tuple[int, int]:
    conv = conn.execute(
        "INSERT INTO conversations (source, external_id, message_count, measured_at) "
        "VALUES ('claude-code', ?, 1, ?)", (external_id, TS),
    ).lastrowid
    msg = conn.execute(
        "INSERT INTO conversation_messages (conversation_id, external_id, role, author, at, body, "
        "truncated, redacted) VALUES (?, 'm1', 'user', 'loic', ?, 'bonjour', 0, 0)", (conv, TS),
    ).lastrowid
    return conv, msg


@pytest.fixture
def at_0010(settings):
    """A 0010 database holding a task with its history, a conversation and a message."""
    settings.data_dir.mkdir(parents=True)
    command.upgrade(migrate.alembic_config(settings.db_url), "0010")
    conn = sqlite3.connect(settings.db_path)
    conn.execute(
        "INSERT INTO tasks (title, objective, status, human_owner, collaborators, evidence, "
        "priority, origin, context, created_by, created_at, updated_at, version) VALUES "
        f"('Pont', 'Lire', 'todo', 'loic', '[]', '[]', 'normal', 'note', '[]', 'loic', '{TS}', "
        f"'{TS}', 1)"
    )
    conn.execute(f"INSERT INTO task_history (task_id, actor, at, action, changes) "
                 f"VALUES (1, 'loic', '{TS}', 'created', '{{}}')")
    add_message(conn, "s1")
    conn.commit()
    conn.close()
    return settings


def test_upgrade_keeps_every_row_and_adds_two_empty_columns(at_0010):
    before = counts(at_0010.db_path)
    assert "origin_message_id" not in columns(at_0010.db_path)
    migrate.upgrade(at_0010.db_url)
    assert counts(at_0010.db_path) == before == {
        "tasks": 1, "task_history": 1, "conversations": 1, "conversation_messages": 1
    }
    cols = columns(at_0010.db_path)
    assert cols["origin_message_ref"][2] == "VARCHAR(200)" and cols["origin_message_ref"][3] == 0
    assert cols["origin_message_id"][3] == 0
    with sqlite3.connect(at_0010.db_path) as conn:
        assert conn.execute(
            "SELECT origin_message_id, origin_message_ref, origin FROM tasks"
        ).fetchall() == [(None, None, "note")]
    assert "ix_tasks_origin_message_id" in indexes(at_0010.db_path)


def test_the_foreign_key_is_real_and_sets_null_on_delete(at_0010):
    migrate.upgrade(at_0010.db_url)
    conn = connect(at_0010.db_path)
    [fk] = [r for r in conn.execute("PRAGMA foreign_key_list(tasks)")
            if r[3] == "origin_message_id"]
    assert fk[2] == "conversation_messages" and fk[6] == "SET NULL"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE tasks SET origin_message_id = 999 WHERE id = 1")
    conn.execute("UPDATE tasks SET origin_message_id = 1, origin_message_ref = ? WHERE id = 1",
                 (REF,))
    conn.execute("DELETE FROM conversation_messages WHERE id = 1")
    assert conn.execute(
        "SELECT origin_message_id, origin_message_ref FROM tasks WHERE id = 1"
    ).fetchone() == (None, REF)
    conn.close()


def test_deleting_the_conversation_cascades_to_the_link(at_0010):
    migrate.upgrade(at_0010.db_url)
    conn = connect(at_0010.db_path)
    _conv, msg = add_message(conn, "s2")
    conn.execute("UPDATE tasks SET origin_message_id = ?, origin_message_ref = ? WHERE id = 1",
                 (msg, REF))
    conn.execute("DELETE FROM conversations WHERE external_id = 's2'")
    assert conn.execute(
        "SELECT origin_message_id, origin_message_ref FROM tasks WHERE id = 1"
    ).fetchone() == (None, REF)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_the_migrated_schema_matches_the_models(at_0010):
    migrate.upgrade(at_0010.db_url)
    assert schema_diff(at_0010.db_url) == []


def test_downgrade_then_upgrade_round_trip(at_0010):
    migrate.upgrade(at_0010.db_url)
    conn = connect(at_0010.db_path)
    conn.execute("UPDATE tasks SET origin_message_id = 1, origin_message_ref = ? WHERE id = 1",
                 (REF,))
    conn.commit()
    conn.close()
    before = counts(at_0010.db_path)
    config = migrate.alembic_config(at_0010.db_url)
    command.downgrade(config, "0010")
    cols = columns(at_0010.db_path)
    assert "origin_message_id" not in cols and "origin_message_ref" not in cols
    assert "ix_tasks_origin_message_id" not in indexes(at_0010.db_path)
    assert counts(at_0010.db_path) == before
    with connect(at_0010.db_path) as conn:
        assert conn.execute("SELECT origin FROM tasks").fetchall() == [("note",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    command.upgrade(config, "head")
    assert "origin_message_ref" in columns(at_0010.db_path)
    assert counts(at_0010.db_path) == before
    assert schema_diff(at_0010.db_url) == []


def test_an_empty_database_migrates_to_head(settings):
    settings.data_dir.mkdir(parents=True)
    migrate.upgrade(settings.db_url)
    cols = columns(settings.db_path)
    assert "origin_message_id" in cols and "origin_message_ref" in cols
