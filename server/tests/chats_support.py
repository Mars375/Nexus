"""Rows of the native chat written in raw SQL, for the migration and backup tests (ADR-027).

The fake `hermes` of the channel will join this module with PR 3.
"""

import random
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


# --- Helpers of the API tests (plan lot 2 PR 2) -------------------------------------------------


def chat_settings(tmp_path, **changes):
    """The channel on: the switch and a Hermes binary that does not exist (M13), so no adapter
    is registered and nothing can be launched."""
    from nexus.chats.settings import ChatSettings
    from nexus.config import Settings

    changes.setdefault("chats", ChatSettings(hermes_gateway=True))
    changes.setdefault("hermes_bin", str(tmp_path / "pas-de-hermes"))
    return Settings(data_dir=tmp_path / "data", **changes)


def api_key() -> str:
    """A `client_key` for the API: a UUID with dashes, which the masking never changes (N5)."""
    return str(uuid.uuid4())


def marker() -> str:
    return "zq" + uuid.uuid4().hex[:10]


def secret() -> str:
    return "ghp_" + "A" * 36


def detail(res) -> dict:
    return res.json()["detail"]


def forbid_processes(monkeypatch) -> None:
    """No test of the chat may start a process (no Hermes before PR 3)."""
    import subprocess

    def refuse(*_args, **_kwargs):
        raise AssertionError("un processus a été lancé")

    monkeypatch.setattr(subprocess, "Popen", refuse)


def new_thread(client, **body) -> str:
    res = client.post("/api/chats", json={"agent": "helios"} | body)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def thread_id(ref: str) -> int:
    return int(ref.removeprefix("nx-chat-"))


def send(client, chat_ref: str, text: str = "bonjour", *, key: str | None = None,
         confirm: str | None = None, **kwargs):
    body = {"text": text, "client_key": key or api_key()}
    if confirm is not None:
        body["confirm_redacted_sha256"] = confirm
    return client.post(f"/api/chats/{chat_ref}/messages", json=body, **kwargs)


def raw(client, sql: str, **params):
    """A write the API never makes (a state the tests need), in its own transaction."""
    from sqlalchemy import text

    with client.app.state.sessionmaker.begin() as session:
        return session.execute(text(sql), params)


def scalar(client, sql: str, **params):
    from sqlalchemy import text

    with client.app.state.sessionmaker() as session:
        return session.execute(text(sql), params).scalar()


def seed_out(client, chat_ref: str, state: str, *, body: str = "semé", code: str | None = None,
             at=None, created_at=None, direction: str = "out", **extra) -> int:
    """A message in any state, written by the ORM (instants stored in UTC, checklist §7)."""
    from nexus.chats.models import ChatMessage
    from nexus.clock import now

    stamp = at or now()
    outgoing = direction == "out"
    message = ChatMessage(
        thread_id=thread_id(chat_ref), direction=direction,
        author="loic" if outgoing else "helios", at=stamp, body=body, redacted=False,
        truncated=False, state=state if outgoing else "received", state_code=code,
        client_key=api_key() if outgoing else None, created_at=created_at or stamp, **extra)
    with client.app.state.sessionmaker.begin() as session:
        session.add(message)
        session.flush()
        return message.id


def db_bytes(settings) -> bytes:
    """`nexus.db` and its `-wal`, read as raw files."""
    data = settings.db_path.read_bytes()
    wal = settings.db_path.with_name(settings.db_path.name + "-wal")
    return data + (wal.read_bytes() if wal.exists() else b"")


# A key the masking changes (drawn from a fixed seed: `redact` flags most, not all, random hex).
HEX_KEY = f"{random.Random(230).getrandbits(128):032x}"
