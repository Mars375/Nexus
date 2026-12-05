"""A fake Hermes `state.db` in WAL mode for the conversation reader tests (plan PR 6, task 2).

Everything is built at runtime under `tmp_path`: no test ever opens Loïc's real Hermes base.
The columns are those the reader names (plan §1, P5), plus trap columns that must never reach
the index (plan case 9) and a `schema_version` table the reader must never cite (P4). Session
ids follow the real `cli` shape, `AAAAMMJJ_HHMMSS_<6 hex>`, drawn from a counter.

The base is held open by a writer connection by default: Hermes running, so `-wal` and `-shm`
exist. `release()` closes it (Hermes stopped: SQLite removes both files).
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

SESSION_COLUMNS = {
    "id": "TEXT PRIMARY KEY",
    "source": "TEXT NOT NULL",
    "chat_type": "TEXT",
    "title": "TEXT",
    "cwd": "TEXT",
    "profile_name": "TEXT",
    "started_at": "REAL NOT NULL DEFAULT 0",
    "ended_at": "REAL",
    "archived": "INTEGER NOT NULL DEFAULT 0",
    "auto_archived": "INTEGER NOT NULL DEFAULT 0",
    "hidden": "INTEGER NOT NULL DEFAULT 0",
    "system_prompt": "TEXT",  # trap
    "model_config": "TEXT",  # trap
}
MESSAGE_COLUMNS = {
    "id": "INTEGER PRIMARY KEY AUTOINCREMENT",
    "session_id": "TEXT NOT NULL",
    "role": "TEXT NOT NULL",
    "content": "TEXT",
    "timestamp": "REAL NOT NULL",
    "display_kind": "TEXT",
    "_compressed_summary": "INTEGER NOT NULL DEFAULT 0",
    "active": "INTEGER NOT NULL DEFAULT 1",
    "compacted": "INTEGER NOT NULL DEFAULT 0",
    "message_uid": "TEXT",
    "api_content": "TEXT",  # trap
    "reasoning": "TEXT",  # trap
}
_BASE = datetime(2026, 11, 5, 14, 30, 0, tzinfo=UTC)


def fake_secret() -> str:
    return "ghp_" + "A" * 36


@dataclass(frozen=True)
class Snapshot:
    names: tuple[str, ...]
    db_sha256: str
    db_mtime_ns: int
    wal_size: int | None


class HermesDb:
    def __init__(self, tmp_path: Path, *, folder: str = "hermes", drop: tuple[str, ...] = (),
                 id_type: str = "INTEGER", held: bool = True) -> None:
        self.dir = tmp_path / folder
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "state.db"
        self._count = 0
        self._writer: sqlite3.Connection | None = None
        sessions = {k: v for k, v in SESSION_COLUMNS.items() if f"sessions.{k}" not in drop}
        messages = {k: v for k, v in MESSAGE_COLUMNS.items() if f"messages.{k}" not in drop}
        if id_type != "INTEGER":
            messages["id"] = f"{id_type} PRIMARY KEY"
        conn = sqlite3.connect(self.path, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(_table("sessions", sessions))
            conn.execute(_table("messages", messages))
            if "session_id" in messages and "timestamp" in messages:
                conn.execute("CREATE INDEX idx_messages_session ON messages(session_id, "
                             "timestamp)")
            conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
            conn.execute("INSERT INTO schema_version VALUES (33)")
        finally:
            conn.close()
        if held:
            self.hold()

    # -- the writer (Hermes running or not) -----------------------------------------------

    def hold(self) -> None:
        if self._writer is None:
            self._writer = sqlite3.connect(self.path, isolation_level=None,
                                           check_same_thread=False)
            self._writer.execute("PRAGMA journal_mode=WAL")
            self._writer.execute("SELECT count(*) FROM sessions").fetchone()

    def release(self) -> None:
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        if self._writer is not None:
            return self._writer.execute(sql, params)
        conn = sqlite3.connect(self.path, isolation_level=None)
        try:
            cur = conn.execute(sql, params)
            cur.fetchall()
            return cur
        finally:
            conn.close()

    # -- content --------------------------------------------------------------------------

    def new_id(self) -> str:
        self._count += 1
        at = _BASE + timedelta(seconds=self._count)
        return f"{at:%Y%m%d_%H%M%S}_{self._count:06x}"

    def session(self, source: str = "cli", *, chat_type: str | None = None,
                title: str | None = None, cwd: str | None = None, profile: str | None = "default",
                archived: int = 0, auto_archived: int = 0, hidden: int = 0,
                session_id: str | None = None, trap: str | None = None) -> str:
        session_id = session_id or self.new_id()
        self.execute(
            "INSERT INTO sessions (id, source, chat_type, title, cwd, profile_name, archived, "
            "auto_archived, hidden, system_prompt, model_config) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, source, chat_type, title, cwd, profile, archived, auto_archived,
             hidden, trap, trap))
        return session_id

    def message(self, session: str, role: str = "user", content: object = "bonjour",
                at: datetime | float = _BASE, *, display_kind: str | None = None,
                summary: int = 0, active: int = 1, compacted: int = 0,
                content_hex: str | None = None, trap: str | None = None,
                message_id: int | None = None) -> int:
        ts = at.timestamp() if isinstance(at, datetime) else at
        value = "CAST(x'" + content_hex + "' AS TEXT)" if content_hex is not None else "?"
        params = () if content_hex is not None else (content,)
        cur = self.execute(
            "INSERT INTO messages (id, session_id, role, content, timestamp, display_kind, "
            f"_compressed_summary, active, compacted, api_content, reasoning) VALUES (?, ?, ?, "
            f"{value}, ?, ?, ?, ?, ?, ?, ?)",
            (message_id, session, role, *params, ts, display_kind, summary, active, compacted,
             trap, trap))
        return cur.lastrowid

    def messages(self, session: str, n: int, *, start: datetime, step: timedelta =
                 timedelta(seconds=1), text: str = "message {i}") -> list[int]:
        """`n` alternating user/assistant messages, in one transaction."""
        rows = [(session, "user" if i % 2 == 0 else "assistant", text.format(i=i),
                 (start + i * step).timestamp()) for i in range(n)]
        conn = self._writer or sqlite3.connect(self.path, isolation_level=None)
        try:
            conn.execute("BEGIN")
            conn.executemany("INSERT INTO messages (session_id, role, content, timestamp) "
                             "VALUES (?, ?, ?, ?)", rows)
            conn.execute("COMMIT")
            last = conn.execute("SELECT max(id) FROM messages").fetchone()[0]
        finally:
            if conn is not self._writer:
                conn.close()
        return list(range(last - n + 1, last + 1))

    # -- observation ----------------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        wal = self.path.with_name("state.db-wal")
        return Snapshot(
            tuple(sorted(os.listdir(self.dir))),
            hashlib.sha256(self.path.read_bytes()).hexdigest(),
            os.stat(self.path).st_mtime_ns,
            os.stat(wal).st_size if wal.exists() else None,
        )


def _table(name: str, columns: dict[str, str]) -> str:
    return f"CREATE TABLE {name} (" + ", ".join(f"{k} {v}" for k, v in columns.items()) + ")"
