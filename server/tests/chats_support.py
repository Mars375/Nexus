"""Rows of the native chat written in raw SQL, for the migration and backup tests (ADR-027).

The fake `hermes` of the channel will join this module with PR 3.
"""

import sqlite3
import uuid

TS = "2026-12-07T09:00:00+00:00"


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def key() -> str:
    """A fresh `client_key` (32 hex characters, within 8 to 64)."""
    return uuid.uuid4().hex


def add_thread(conn, **extra) -> int:
    columns = {
        "channel": "hermes-gateway", "agent": "helios", "created_by": "loic",
        "created_at": TS, "last_message_at": TS, "message_count": 0,
    } | extra
    cur = conn.execute(
        f"INSERT INTO chat_threads ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)})", tuple(columns.values()),
    )
    return cur.lastrowid


def add_message(conn, thread_id, body="bonjour", direction="out", state=None, **extra) -> int:
    """An outgoing message (`queued`, with a fresh key) unless told otherwise; an incoming one
    is `received` without key."""
    outgoing = direction == "out"
    columns = {
        "thread_id": thread_id, "direction": direction,
        "author": "loic" if outgoing else "helios", "at": TS, "body": body,
        "redacted": 0, "truncated": 0,
        "state": state or ("queued" if outgoing else "received"),
        "client_key": key() if outgoing else None, "created_at": TS,
    } | extra
    cur = conn.execute(
        f"INSERT INTO chat_messages ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)})", tuple(columns.values()),
    )
    return cur.lastrowid


def matches(conn, term: str) -> list[int]:
    rows = conn.execute("SELECT rowid FROM chat_fts WHERE chat_fts MATCH ?", (term,))
    return [rowid for (rowid,) in rows]


def integrity(conn) -> None:
    # rank=1 also compares the index with its content table, chat_messages.
    conn.execute("INSERT INTO chat_fts(chat_fts, rank) VALUES('integrity-check', 1)")


def populate_0011(path) -> None:
    """A task born from a chat message (`nx-chatmsg-1`), a run, an event, a conversation and an
    indexed message: what must survive 0012 up and down."""
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO tasks (title, objective, status, human_owner, collaborators, evidence, "
        "priority, context, created_by, created_at, updated_at, version, origin_message_ref) "
        f"VALUES ('Pont', 'Lire', 'todo', 'loic', '[]', '[]', 'normal', '[]', 'loic', '{TS}', "
        f"'{TS}', 1, 'nx-chatmsg-1')"
    )
    conn.execute(
        "INSERT INTO runs (task_id, executor, agent, dispatched_by, client_key, brief, status, "
        f"created_at, version) VALUES (1, 'codex', 'codex', 'loic', 'k', 'b', 'running', '{TS}', 1)"
    )
    conn.execute(
        "INSERT INTO events (actor, actor_event_id, at, received_at, task_id, kind, subject, "
        "payload, evidence, needs, redacted, origin, effects) VALUES "
        f"('codex', 'e1', '{TS}', '{TS}', 1, 'working', 'Lecture', '{{}}', '[]', '[]', '[]', "
        "'api', '[]')"
    )
    conn.execute(
        "INSERT INTO conversations (source, external_id, message_count, measured_at) "
        f"VALUES ('claude-code', 's1', 1, '{TS}')"
    )
    conn.execute(
        "INSERT INTO conversation_messages (conversation_id, external_id, role, author, at, body, "
        f"truncated, redacted) VALUES (1, 'm1', 'user', 'loic', '{TS}', 'pontlevis', 0, 0)"
    )
    conn.commit()
    conn.close()


OTHER_TABLES = ("tasks", "runs", "events", "conversations", "conversation_messages")


def counts(path) -> dict[str, int]:
    with sqlite3.connect(path) as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in OTHER_TABLES}


def names(path, kind: str, pattern: str) -> set[str]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = ? AND name LIKE ?", (kind, pattern)
        )
        return {name for (name,) in rows}


def version(path) -> str:
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
