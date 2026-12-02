"""The pass driver shared by the session readers (spec §6.1, §6.4, §6.6; plan PR 3 §3.2).

One pass over one source: the root is checked again, the files are taken most recent first under
the source's budgets, each is planned then read by the reader's callbacks, and the presence of
the sessions is marked only after a listing this very pass judged complete. A stop is checked
between files; a database error interrupts the pass with a fixed code. The store and the paths
are always reached through their modules, at call time (tests replace them).

Logs carry fixed codes and counts only: never a path, a session id, a content nor `str(exc)`.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nexus.conversations import jsonl_tail, paths, store
from nexus.conversations.cursor_rules import Plan, Policy, unchanged
from nexus.conversations.masking import ParsedMessage
from nexus.conversations.models import ConversationCursor
from nexus.conversations.state import CursorWrite, ProcessState, SessionMeta, SourceStatus

log = logging.getLogger("nexus.conversations")

DEGRADED_MIN_LINES = 20  # plan A11: below this, half of the lines bad says nothing
INCOMPLETE = ("level_dir_unreadable", "file_unreadable")


class _Stop(Exception):
    """The pass stops for this source; `code` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _transient(exc: Exception) -> bool:
    text = str(getattr(exc, "orig", exc)).lower()
    return isinstance(exc, OperationalError) and ("locked" in text or "busy" in text)


def db_code(exc: Exception) -> str:
    return "db_busy" if _transient(exc) else "db_error"


@dataclass
class _Pass:
    source: str
    factory: sessionmaker[Session]
    policy: Policy
    stopping: threading.Event
    now: datetime
    read_left: int
    messages_left: int
    status: SourceStatus = field(default_factory=SourceStatus)
    bad: int = 0
    # path key -> session id written by this pass (Codex: the presence of a session).
    sessions: dict[str, str] = field(default_factory=dict)

    def write(self, external_id: str, meta: SessionMeta | None, messages: list[ParsedMessage],
              cursor: CursorWrite) -> None:
        try:
            store.write_batch(self.factory, source=self.source, external_id=external_id,
                              session_meta=meta, messages=messages, cursor=cursor, now=self.now)
        except SQLAlchemyError as exc:
            raise _Stop(db_code(exc)) from None
        self.status.messages_written += len(messages)
        self.messages_left -= len(messages)
        if cursor.session_external_id is not None:
            self.sessions[cursor.path_key] = cursor.session_external_id


Planner = Callable[[ConversationCursor | None, paths.Candidate, Policy], Plan]
Reader = Callable[[_Pass, paths.Candidate, ConversationCursor | None, Plan], None]
Present = Callable[[_Pass, paths.Listing, dict[str, ConversationCursor]], set[str]]


def run_pass(source: str, factory: sessionmaker[Session], configured_root: Path,
             policy: Policy, *, stopping: threading.Event, state: ProcessState, now: datetime,
             read_budget: int, message_budget: int,
             list_files: Callable[[paths.Root], paths.Listing], plan_file: Planner,
             read_file: Reader, present_ids: Present,
             line_codes: frozenset[str]) -> SourceStatus:
    run = _Pass(source, factory, policy, stopping, now, read_budget, message_budget)
    run.status.last_pass_at = now
    # Only a listing judged complete by this very pass may name the files present (spec §6.6).
    state.listed.pop(source, None)
    try:
        listing = list_files(paths.check_root(configured_root, source))
    except paths.SourceRefused as exc:
        run.status.state, run.status.code = "unavailable", exc.code
        log_status(source, run.status, line_codes)
        return run.status
    run.status.codes.update(listing.codes)
    complete = not any(listing.codes[code] for code in INCOMPLETE)
    old: list[paths.Candidate] = []
    cursors: dict[str, ConversationCursor] = {}
    try:
        cursors = store.load_cursors(factory, source)
        for candidate in sorted(listing.candidates, key=lambda c: (-c.mtime_ns, c.path_key)):
            if stopping.is_set():
                raise _Stop("stopping")
            cursor = cursors.get(candidate.path_key)
            decided = plan_file(cursor, candidate, policy)
            if decided.action == "mark_old":
                if cursor is None or not unchanged(cursor, candidate):
                    old.append(candidate)
            elif decided.action == "wait":  # too recent to read: no cursor written
                run.status.codes["recent"] += 1
            elif decided.action == "read":
                if run.read_left < jsonl_tail.LINE_MAX or run.messages_left <= 0:
                    run.status.state = "partial"  # plan A4: the rest waits for the next pass
                    continue
                read_file(run, candidate, cursor, decided)
        store.mark_old(factory, source=source, candidates=old, now=now)
    except _Stop as stop:
        run.status.state, run.status.code = "interrupted", stop.code
        if stop.code != "stopping":
            run.status.codes[stop.code] += 1
    except SQLAlchemyError as exc:
        run.status.state = "interrupted"
        run.status.code = db_code(exc)
        run.status.codes[run.status.code] += 1
    judged = run.status.lines_judged
    if run.status.state in ("ok", "partial") and judged >= DEGRADED_MIN_LINES \
            and 2 * run.bad >= judged:  # an interruption keeps its state and its code
        run.status.state = "degraded"
    if complete and run.status.state in ("ok", "partial"):
        _presence(run, listing, state, present_ids(run, listing, cursors))
    log_status(source, run.status, line_codes)
    return run.status


def _presence(run: _Pass, listing: paths.Listing, state: ProcessState,
              present: set[str]) -> None:
    absent = state.absent_passes.setdefault(run.source, Counter())
    try:
        store.mark_presence(run.factory, source=run.source, present=present,
                            absent_passes=absent, now=run.now)
    except SQLAlchemyError as exc:
        run.status.state = "interrupted"
        run.status.code = db_code(exc)
        run.status.codes[run.status.code] += 1
        return
    state.listed[run.source] = frozenset(c.path_key for c in listing.candidates)


def log_status(source: str, status: SourceStatus, line_codes: frozenset[str]) -> None:
    dropped = sum(n for code, n in status.codes.items() if code in line_codes)
    detail = ", ".join(f"{code}={n}" for code, n in sorted(status.codes.items()) if n)
    log.info(
        "conversations %s : état=%s%s, %d fichiers lus, %d messages écrits, %d octets, "
        "%d lignes écartées (%s)", source, status.state,
        f" ({status.code})" if status.code else "", status.files_read,
        status.messages_written, status.bytes_read, dropped, detail or "aucun code")
