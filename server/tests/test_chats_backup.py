"""Backups keep the native chat (ADR-027, spec lot 2 §3.5): unlike the conversation index, the
threads and messages are the truth, copied row for row with their ids and searchable after the
copy's VACUUM; a reference deleted before a backup is never handed out again after a restore."""

import shutil
import sqlite3
import uuid

import pytest
from chats_support import add_message, add_thread, connect, integrity, matches
from conftest import ActorClient, tailscale_json
from test_conversations_backup import CONVERSATION_TABLES
from test_conversations_backup import fill as fill_conversations

from nexus import backup, migrate
from nexus.app import create_app

CHAT_TABLES = ("chat_threads", "chat_messages")


def fill_chats(path) -> list[str]:
    """Two threads, five messages (incoming ones and an `unknown`); one marker per message."""
    markers = ["zq" + uuid.uuid4().hex for _ in range(5)]
    conn = connect(path)
    first, second = add_thread(conn, title="Pont"), add_thread(conn)
    sent = add_message(conn, first, body=markers[0], state="answered")
    add_message(conn, first, body=markers[1], direction="in", in_reply_to=sent, hermes_row_id=1)
    add_message(conn, first, body=markers[2], state="unknown")
    add_message(conn, second, body=markers[3], state="failed")
    add_message(conn, second, body=markers[4], direction="in", hermes_row_id=2)
    conn.commit()
    conn.close()
    return markers


@pytest.fixture
def at_head(settings):
    settings.data_dir.mkdir(parents=True)
    migrate.upgrade(settings.db_url)
    fill_conversations(settings.db_path)
    return settings, fill_chats(settings.db_path)


def dump(path, query: str) -> list[tuple]:
    with sqlite3.connect(path) as conn:
        return conn.execute(query).fetchall()


def test_a_backup_keeps_the_chat_row_for_row_and_searchable(at_head):
    settings, markers = at_head

    target = backup.backup(settings.db_path, settings.backup_dir, keep=3)

    for table in CHAT_TABLES:
        query = f"SELECT * FROM {table} ORDER BY id"
        assert dump(target, query) == dump(settings.db_path, query) != []
    sequence = "SELECT name, seq FROM sqlite_sequence WHERE name LIKE 'chat%' ORDER BY name"
    assert dump(target, sequence) == dump(settings.db_path, sequence) == [
        ("chat_messages", 5), ("chat_threads", 2),
    ]
    conn = connect(target)
    try:
        for n, marker in enumerate(markers, start=1):
            assert matches(conn, marker) == [n]
        integrity(conn)
    finally:
        conn.close()
    for table in CONVERSATION_TABLES:  # the index of lot 1 is still emptied
        assert dump(target, f"SELECT count(*) FROM {table}") == [(0,)]


def test_a_deleted_reference_is_never_handed_out_again_after_a_restore(at_head):
    settings, _markers = at_head
    conn = connect(settings.db_path)
    conn.execute("DELETE FROM chat_threads WHERE id = 2")  # the last thread, messages 4 and 5
    conn.commit()
    conn.close()
    target = backup.backup(settings.db_path, settings.backup_dir, keep=3)
    settings.db_path.unlink()
    shutil.copyfile(target, settings.db_path)

    with ActorClient(create_app(settings, nodes_runner=tailscale_json)):
        pass

    conn = connect(settings.db_path)
    try:
        thread = add_thread(conn)
        message = add_message(conn, thread)
        conn.commit()
    finally:
        conn.close()
    assert (thread, message) == (3, 6)


def test_older_backups_keep_a_thread_deleted_afterwards(at_head):
    settings, markers = at_head
    before = backup.backup(settings.db_path, settings.backup_dir, keep=3)
    conn = connect(settings.db_path)
    conn.execute("DELETE FROM chat_threads WHERE id = 2")
    conn.commit()
    conn.close()

    after = backup.backup(settings.db_path, settings.backup_dir, keep=3)

    query = "SELECT id FROM chat_threads ORDER BY id"
    assert dump(before, query) == [(1,), (2,)]
    assert dump(after, query) == [(1,)]
    with sqlite3.connect(before) as conn:
        assert matches(conn, markers[3]) == [4]
    with sqlite3.connect(after) as conn:
        assert matches(conn, markers[3]) == []
