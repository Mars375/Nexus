"""One pass over Hermes `state.db` (spec §5.3, §6.1 to §6.6; plan PR 6 §5, P1 to P12).

The base is only opened while Hermes runs (`hermes_idle` otherwise), through one read-only
connection for the pass, closed in a `finally`. One cursor row covers the id range
`[window_from_id, last_row_id]`: a pass reads forward above it first, then catches up below it
when the window widened, by decreasing id, in batches of 500 rows under a budget of 8 MiB of
content and 2 000 rows. Every batch is parsed and masked once its read transaction is over,
then written with the cursor in one `nexus.db` transaction, so a crash between two batches
leaves the last committed one, and the unique keys absorb the next reading.

Logs carry fixed codes and counts only: never a path, a session id, a content nor `str(exc)`.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nexus.conversations import paths, read_hermes, retention, store
from nexus.conversations.cursor_rules import Policy
from nexus.conversations.hermes_rules import HermesPlan, plan_hermes, sources_digest
from nexus.conversations.parse_hermes import BAD, LINE_CODES, parse_row, valid_session_id
from nexus.conversations.passes import DEGRADED_MIN_LINES, _Stop, db_code, log_status
from nexus.conversations.state import CursorWrite, ProcessState, SessionMeta, SourceStatus

SOURCE = "hermes"
PATH_KEY = "state.db"
READ_BUDGET = 8 << 20
MESSAGE_BUDGET = 2000
BATCH = 500
ROW_MAX_BYTES = 256 << 10  # a batch starts only with room for one long row (plan A4)
STOP_CHECK_ROWS = 200
CODES = LINE_CODES | {"hermes_idle", "companion_refused", "hermes_open", "hermes_busy",
                      "hermes_error", "schema_columns", "db_replaced", "ids_behind", "db_busy",
                      "db_error"}


@dataclass
class _Run:
    factory: sessionmaker[Session]
    policy: Policy
    sources: tuple[str, ...]
    helios_profile: str
    stopping: threading.Event
    state: ProcessState
    now: datetime
    read_left: int
    messages_left: int
    file_id: str
    size: int
    mtime_ns: int
    status: SourceStatus = field(default_factory=SourceStatus)
    bad: int = 0
    metas: dict[str, SessionMeta] = field(default_factory=dict)
    kept: tuple | None = None  # the cursor as it stands in `nexus.db`

    @property
    def digest(self) -> str:
        return sources_digest(self.sources)

    def room(self) -> bool:
        return self.messages_left > 0 and self.read_left >= ROW_MAX_BYTES

    def check_stop(self) -> None:
        if self.stopping.is_set():
            raise _Stop("stopping")

    def batch(self, conn: sqlite3.Connection, sql: str, bounds: tuple[int, int]) -> tuple[
            list, bool]:
        n = min(BATCH, self.messages_left)
        rows, exhausted = read_hermes.fetch(conn, sql, (*bounds, *self.sources, n), n,
                                            self.read_left)
        size = sum(len(r[4]) for r in rows if isinstance(r[4], bytes))
        self.read_left -= size
        self.messages_left -= len(rows)
        self.status.bytes_read += size
        return rows, exhausted

    def parse(self, rows: list) -> list[tuple[str, SessionMeta, list]]:
        """Parsed and masked after the read transaction ended; grouped by session."""
        groups: dict[str, tuple[SessionMeta, list]] = {}
        status = self.status
        for i, row in enumerate(rows, 1):
            got = parse_row(row, helios_profile=self.helios_profile,
                            not_before=self.policy.retention_start, metas=self.metas)
            status.lines_judged += 1
            if got.reason:
                status.codes[got.reason] += 1
                self.bad += got.reason in BAD
            if got.kind == "message":
                groups.setdefault(got.session_id, (got.meta, []))[1].append(got.message)
            if i % STOP_CHECK_ROWS == 0:
                self.check_stop()
        return [(sid, meta, messages) for sid, (meta, messages) in groups.items()]

    def write(self, groups: list, *, last: int, window_from: int, state: str) -> None:
        cursor = CursorWrite(PATH_KEY, self.file_id, self.size, self.mtime_ns, 0, self.digest,
                             None, state, last_row_id=last, window_from_id=window_from)
        try:
            store.write_groups(self.factory, source=SOURCE, groups=groups, cursor=cursor,
                               now=self.now)
        except SQLAlchemyError as exc:
            raise _Stop(db_code(exc)) from None
        self.status.messages_written += sum(len(messages) for _, _, messages in groups)
        self.kept = (self.file_id, self.digest, last, window_from, state)


def _plan(run: _Run, conn: sqlite3.Connection) -> HermesPlan:
    try:
        kept = store.load_cursors(run.factory, SOURCE).get(PATH_KEY)
    except SQLAlchemyError as exc:
        raise _Stop(db_code(exc)) from None
    if kept is not None:
        run.kept = (kept.file_id, kept.head_sha256, kept.last_row_id, kept.window_from_id,
                    kept.state)
    top = read_hermes.max_id(conn)
    start = read_hermes.window_start_id(conn, run.sources, run.policy.window_start.timestamp())
    decided = plan_hermes(kept, file_id=run.file_id, digest=run.digest, start_id=start,
                          max_id=top)
    if decided.reset:  # another base at the same path: an id may name another message (P11)
        result = retention.drop_source(run.factory, SOURCE, run.state, run.stopping)
        if not result.complete:
            raise _Stop(result.code or "db_error")
        run.status.codes["db_replaced"] += 1
        run.kept = None
        decided = plan_hermes(None, file_id=run.file_id, digest=run.digest, start_id=start,
                              max_id=top)
    if decided.behind:
        run.status.codes["ids_behind"] += 1
    run.status.reads_from_zero += run.kept is None or kept.last_row_id is None \
        or kept.head_sha256 != run.digest
    return decided


def _read(run: _Run, conn: sqlite3.Connection) -> str:
    """Forward first, then the catch-up; the cursor state of the pass (`ok` or `partial`)."""
    decided = _plan(run, conn)
    after, upto, window_from = decided.after, decided.upto, decided.window_from
    catch_up = decided.catch_up
    forward_sql = read_hermes.forward_sql(len(run.sources))
    while after < upto and run.room():
        run.check_stop()
        rows, exhausted = run.batch(conn, forward_sql, (after, upto))
        groups = run.parse(rows)
        after = upto if exhausted or not rows else rows[-1][0]
        done = after >= upto and catch_up is None
        run.write(groups, last=after, window_from=window_from, state="ok" if done else "partial")
        run.check_stop()
    if after >= upto and catch_up is not None:
        start, below = catch_up
        catch_up_sql = read_hermes.catch_up_sql(len(run.sources))
        while below > start and run.room():
            run.check_stop()
            rows, exhausted = run.batch(conn, catch_up_sql, (start, below))
            groups = run.parse(rows)
            below = start if exhausted or not rows else rows[-1][0]
            window_from = below
            run.write(groups, last=after, window_from=window_from,
                      state="ok" if below <= start else "partial")
            run.check_stop()
        if below <= start:
            catch_up = None
    state = "ok" if after >= upto and catch_up is None else "partial"
    wanted = (run.file_id, run.digest, after, window_from, state)
    if run.kept != wanted:  # nothing was read, yet the cursor must say where it stands
        run.write([], last=after, window_from=window_from, state=state)
    return state


def _open_code(exc: sqlite3.Error) -> str:
    text = str(exc).lower()
    return "hermes_busy" if "locked" in text or "busy" in text else "hermes_error"


def hermes_pass(factory: sessionmaker[Session], configured_db: Path, policy: Policy, *,
                sources: Sequence[str], helios_profile: str, stopping: threading.Event,
                state: ProcessState, now: datetime, read_budget: int = READ_BUDGET,
                message_budget: int = MESSAGE_BUDGET) -> SourceStatus:
    """`policy` has no quiet period. Never raises a source or database error."""
    status = SourceStatus(last_pass_at=now)
    # Only a pass that read the base through may name the sessions present (P8).
    state.listed.pop(SOURCE, None)
    try:
        root = paths.check_root(configured_db, SOURCE)
        code = read_hermes.check_companions(root)
        info = os.lstat(root.path)
    except paths.SourceRefused as exc:
        code = exc.code
    except OSError:
        code = "root_missing"
    if code is not None:
        status.state, status.code = "unavailable", code
        log_status(SOURCE, status, LINE_CODES)
        return status
    run = _Run(factory, policy, tuple(sources), helios_profile, stopping, state, now,
               read_budget, message_budget, f"{root.ident[0]}:{root.ident[1]}", info.st_size,
               info.st_mtime_ns, status)
    present: set[str] | None = None
    schema_checked = False
    try:
        with read_hermes.connect(root) as conn:
            if not read_hermes.check_schema(conn):
                status.state, status.code = "incompatible", "schema_columns"
            else:
                schema_checked = True
                status.files_read = 1
                status.state = _read(run, conn)
                present = read_hermes.present_sessions(conn, run.sources, valid_session_id)
    except paths.SourceRefused as exc:
        status.state, status.code = "unavailable", exc.code
    except _Stop as stop:
        status.state, status.code = "interrupted", stop.code
        if stop.code != "stopping":
            status.codes[stop.code] += 1
    except sqlite3.Error as exc:
        code = _open_code(exc)
        if code == "hermes_error" and not schema_checked:
            status.state, status.code = "unavailable", "hermes_open"
        else:
            status.state, status.code = "interrupted", code
        status.codes[status.code] += 1
    judged = status.lines_judged
    if status.state in ("ok", "partial") and judged >= DEGRADED_MIN_LINES \
            and 2 * run.bad >= judged:
        status.state = "degraded"
    if present is not None and status.state in ("ok", "partial"):
        _presence(run, present)
    log_status(SOURCE, status, LINE_CODES)
    return status


def _presence(run: _Run, present: set[str]) -> None:
    absent = run.state.absent_passes.setdefault(SOURCE, Counter())
    try:
        store.mark_presence(run.factory, source=SOURCE, present=present, absent_passes=absent,
                            now=run.now)
    except SQLAlchemyError as exc:
        run.status.state = "interrupted"
        run.status.code = db_code(exc)
        run.status.codes[run.status.code] += 1
        return
    run.state.listed[SOURCE] = frozenset({PATH_KEY})
