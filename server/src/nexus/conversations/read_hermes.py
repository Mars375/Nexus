"""Read-only access to Hermes `state.db` (spec §5.3, §15.2; plan PR 6 §4, P1, P4, P5, P12, P13).

The base is live, in WAL mode, and belongs to another tool: nothing is ever written to it. It is
only opened while Hermes runs (its `-wal` and `-shm` exist: a `mode=ro` connection would create
them otherwise), through a `file:` URI with `mode=ro` and `query_only`, and its identity is
checked again once the connection exists. Only `sessions` and `messages` are cited, by named
columns; every query is a short read transaction, its cursor closed before anything is masked.
Text comes back as bytes, decoded by the caller row by row (a bad row never breaks a batch).
"""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from nexus.adapters.run_commit_scan import is_link
from nexus.conversations import paths

BUSY_TIMEOUT_MS = 2000
CONTENT_CHARS = 65536  # read at most this much of a message (plan §4)
COMPANIONS = ("state.db-wal", "state.db-shm")
SESSION_COLUMNS = frozenset({"id", "source", "chat_type", "title", "cwd", "profile_name",
                             "archived", "auto_archived", "hidden"})
MESSAGE_COLUMNS = frozenset({"id", "session_id", "role", "content", "timestamp", "display_kind",
                             "_compressed_summary", "active", "compacted"})

_SESSION_KEPT = (
    "COALESCE(s.chat_type, '') IN ('', 'dm') "
    "AND COALESCE(s.archived, 0) = 0 AND COALESCE(s.auto_archived, 0) = 0 "
    "AND COALESCE(s.hidden, 0) = 0"
)
_MESSAGE_KEPT = (
    "m.role IN ('user', 'assistant') "
    "AND COALESCE(m.display_kind, '') = '' "
    "AND COALESCE(m._compressed_summary, 0) = 0 "
    "AND (m.active = 1 OR m.compacted = 1) "
    "AND typeof(m.content) = 'text' AND m.content <> ''"
)
_COLUMNS = (
    f"m.id, m.session_id, m.role, m.timestamp, substr(m.content, 1, {CONTENT_CHARS}), "
    "s.source, s.title, s.cwd, s.profile_name"
)
MAX_ID = "SELECT max(id) FROM messages"


def _marks(n: int) -> str:
    """`?` placeholders for `n` bound sources: built from their number, never their text."""
    if n < 1:
        raise ValueError("au moins une source")
    return ", ".join("?" * n)


def _eligible(n: int) -> str:
    return f"s.source IN ({_marks(n)}) AND {_SESSION_KEPT} AND {_MESSAGE_KEPT}"


def window_sql(n: int) -> str:
    return (f"SELECT min(m.id) FROM sessions AS s JOIN messages AS m ON m.session_id = s.id "
            f"WHERE s.source IN ({_marks(n)}) AND m.timestamp >= ?")


def forward_sql(n: int) -> str:
    """Params: (after, upto, *sources, limit)."""
    return (f"SELECT {_COLUMNS} FROM messages AS m JOIN sessions AS s ON s.id = m.session_id "
            f"WHERE m.id > ? AND m.id <= ? AND {_eligible(n)} ORDER BY m.id LIMIT ?")


def catch_up_sql(n: int) -> str:
    """Params: (start, below, *sources, limit)."""
    return (f"SELECT {_COLUMNS} FROM messages AS m JOIN sessions AS s ON s.id = m.session_id "
            f"WHERE m.id >= ? AND m.id < ? AND {_eligible(n)} ORDER BY m.id DESC LIMIT ?")


def present_sql(n: int) -> str:
    return (f"SELECT s.id FROM sessions AS s WHERE s.source IN ({_marks(n)}) "
            f"AND {_SESSION_KEPT}")


def check_companions(root: paths.Root) -> str | None:
    """None when `state.db-wal` and `state.db-shm` both exist as plain files; `hermes_idle`
    when one is missing (Hermes stopped: opening would create them, P1); `companion_refused`
    for a link, a junction, a hard link or anything but a regular file."""
    refused = False
    for name in COMPANIONS:
        try:
            info = os.lstat(root.path.with_name(name))
        except FileNotFoundError:
            return "hermes_idle"
        except OSError:
            refused = True
            continue
        if is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            refused = True
    return "companion_refused" if refused else None


@contextmanager
def connect(root: paths.Root) -> Iterator[sqlite3.Connection]:
    """One read-only connection for the pass, always closed on exit (P12). `sqlite3.Error` on
    opening; `paths.SourceRefused("root_substituted")` when the base changed identity."""
    uri = root.path.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    try:
        conn.text_factory = bytes
        conn.execute("PRAGMA query_only=ON")
        conn.execute(f"PRAGMA busy_timeout={int(BUSY_TIMEOUT_MS)}")
        try:
            info = os.lstat(root.path)
        except OSError:  # gone or unreadable since the checks: same refusal, never raised out
            raise paths.SourceRefused("root_substituted") from None
        if (info.st_dev, info.st_ino) != root.ident or info.st_nlink != 1:
            raise paths.SourceRefused("root_substituted")
        yield conn
    finally:
        conn.close()


def _ascii(value: object) -> str | None:
    if isinstance(value, bytes):
        try:
            return value.decode("ascii")
        except UnicodeDecodeError:
            return None
    return value if isinstance(value, str) else None


def _table_info(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, int]]:
    cur = conn.execute(f"PRAGMA table_info({table})")  # a constant name, never an input
    try:
        rows = cur.fetchall()
    finally:
        cur.close()
    found = {}
    for row in rows:
        name, declared = _ascii(row[1]), _ascii(row[2])
        if name is not None:
            found[name] = ((declared or "").upper(), row[5])
    return found


def check_schema(conn: sqlite3.Connection) -> bool:
    """Every column read exists, and `messages.id` is an INTEGER primary key (P4, P5)."""
    sessions = _table_info(conn, "sessions")
    messages = _table_info(conn, "messages")
    if not SESSION_COLUMNS <= sessions.keys() or not MESSAGE_COLUMNS <= messages.keys():
        return False
    return messages["id"] == ("INTEGER", 1)


def _one(conn: sqlite3.Connection, sql: str, params: Sequence = ()) -> object:
    cur = conn.execute(sql, tuple(params))
    try:
        row = cur.fetchone()
    finally:
        cur.close()
    return row[0] if row else None


def max_id(conn: sqlite3.Connection) -> int:
    """The horizon of the pass; 0 for an empty table."""
    found = _one(conn, MAX_ID)
    return found if isinstance(found, int) else 0


def window_start_id(conn: sqlite3.Connection, sources: Sequence[str], since: float) -> int | None:
    """The lowest id of a message of these sources at or after `since` (epoch seconds), found
    through the covering indexes of the join (P3); None when the window holds none."""
    found = _one(conn, window_sql(len(sources)), (*sources, since))
    return found if isinstance(found, int) else None


def fetch(conn: sqlite3.Connection, sql: str, params: Sequence, max_rows: int,
          max_bytes: int) -> tuple[list[tuple], bool]:
    """Rows one by one, up to `max_rows` or until the content read reaches `max_bytes`, then
    the cursor is closed (ending the read transaction). `exhausted`: the query had no row left
    (never merely because a bound stopped the loop)."""
    rows: list[tuple] = []
    read = 0
    exhausted = False
    cur = conn.execute(sql, tuple(params))
    try:
        while len(rows) < max_rows and read < max_bytes:
            row = cur.fetchone()
            if row is None:
                exhausted = True
                break
            rows.append(row)
            content = row[4]
            read += len(content) if isinstance(content, bytes | str) else 0
    finally:
        cur.close()
    return rows, exhausted


def present_sessions(conn: sqlite3.Connection, sources: Sequence[str],
                     valid: Callable[[str], bool]) -> set[str]:
    """The ids of the sessions kept (source admitted, `dm` or no type, neither archived nor
    hidden), decoded as strict ASCII and kept only when `valid` admits them (P7, P8, P13)."""
    cur = conn.execute(present_sql(len(sources)), tuple(sources))
    try:
        rows = cur.fetchall()
    finally:
        cur.close()
    found = set()
    for (raw,) in rows:
        session_id = _ascii(raw)
        if session_id is not None and valid(session_id):
            found.add(session_id)
    return found
