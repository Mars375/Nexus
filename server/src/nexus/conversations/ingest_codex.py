"""One pass over the Codex rollouts (spec §6.1, §6.3, §6.4, §6.6; plan PR 3 §3.3).

The `.jsonl.zst` files are taken most recent first, under a budget of 8 MiB decompressed and
2 000 messages per pass, and only once they have been quiet for 10 minutes. Each file is
opened, read and closed before its lines are parsed and masked (plan A1). Its first line must be
a `session_meta`: its id keys the conversation, so one session spread over several files is one
conversation, and a resume checks it again on line 0 (read again from 0 if it changed). The
stop flag is checked every 200 lines, every 256 KiB of lines, every 50 joins of text blocks and
every half second, since one long multi-block line costs far more than a short one.

Logs carry fixed codes and counts only: never a path, a session id, a content nor `str(exc)`.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nexus.conversations import paths, store, zst_tail
from nexus.conversations.cursor_rules import Plan, Policy, plan_zst
from nexus.conversations.jsonl_tail import HEAD_BYTES, head_bytes
from nexus.conversations.models import ConversationCursor
from nexus.conversations.parse_codex import CodexLine, parse_line
from nexus.conversations.passes import _Pass, _Stop, db_code, run_pass
from nexus.conversations.state import CursorWrite, ProcessState, SessionMeta, SourceStatus

SOURCE = "codex"
READ_BUDGET = 8 << 20
MESSAGE_BUDGET = 2000
BATCH = 500
QUIET_SECONDS = 600
STOP_CHECK_LINES = 200
STOP_CHECK_BYTES = 256 << 10
STOP_CHECK_JOINS = 50
STOP_CHECK_SECONDS = 0.5
LINE_CODES = frozenset({
    "utf8", "json", "not_object", "field", "role", "injected", "old", "empty", "oversized",
})
CODES = LINE_CODES | {"no_session_meta", "zstd_error", "too_large", "recent", "foreign_session",
                      "session_changed", "substituted", "file_unreadable", "db_busy",
                      "db_error"}
_NAME_SESSION = re.compile(r"([0-9a-f-]{36})\.jsonl\.zst")


def _name_session(candidate: paths.Candidate) -> str | None:
    found = _NAME_SESSION.search(candidate.path.name)
    return found.group(1) if found else None


def _read(candidate: paths.Candidate, cursor: ConversationCursor | None, decided: Plan,
          policy: Policy, budget: int) -> tuple[zst_tail.ZstTail, str, Plan]:
    """Open, read and close; parsing and masking happen after the descriptor is closed. The
    head digest is taken on the compressed bytes, from one snapshot, before the stream."""
    kept_size = min(HEAD_BYTES, (cursor.size or 0) if cursor is not None else 0)
    head_size = min(HEAD_BYTES, candidate.size)
    with paths.opened(candidate) as fd:
        data = head_bytes(fd, max(kept_size, head_size))
        if decided.check_head and cursor is not None \
                and hashlib.sha256(data[:kept_size]).hexdigest() != cursor.head_sha256:
            decided = Plan("read", covered_since=policy.retention_start)  # replaced in place
        tail = zst_tail.read_zst(fd, compressed_end=candidate.size, start=decided.start,
                                 budget=budget, skipping=decided.skipping)
    return tail, hashlib.sha256(data[:head_size]).hexdigest(), decided


def _open(run: _Pass, candidate: paths.Candidate, cursor: ConversationCursor | None,
          decided: Plan) -> tuple[zst_tail.ZstTail, str, Plan] | None:
    try:
        got = _read(candidate, cursor, decided, run.policy, run.read_left)
    except paths.SourceRefused:
        run.status.codes["substituted"] += 1
        return None
    except OSError:
        run.status.codes["file_unreadable"] += 1
        return None
    zt, _, read_plan = got
    status = run.status
    status.files_read += 1
    status.bytes_read += zt.tail.read
    status.reads_from_zero += read_plan.start == 0
    run.read_left -= zt.tail.read
    return got


def _session_of(run: _Pass, zt: zst_tail.ZstTail, start: int) -> CodexLine | None:
    """The `session_meta` of line 0, or None when line 0 is not one (or not complete)."""
    if start == 0:
        lines = zt.tail.lines
        data = lines[0].data if lines and lines[0].start == 0 else None
    else:
        data = zt.head_line
    if data is None:
        return None
    got = parse_line(data, at_file_start=True, not_before=run.policy.retention_start)
    return got if got.kind == "session" else None


def _file(run: _Pass, candidate: paths.Candidate, cursor: ConversationCursor | None,
          decided: Plan) -> None:
    opened = _open(run, candidate, cursor, decided)
    if opened is None:
        return
    zt, head, read_plan = opened
    session = _session_of(run, zt, read_plan.start)
    if read_plan.start > 0 and (session is None or cursor is None
                                or session.session_id != cursor.session_external_id):
        # Another session behind the same identity: read again from 0, under its own id, at
        # the next pass. Rereading here could find this pass's budget spent and leave the
        # cursor where it was, so every pass would burn its budget on the same resume.
        run.status.codes["session_changed"] += 1
        run.status.state = "partial"
        _write_cursor(run, CursorWrite(
            candidate.path_key, candidate.file_id, candidate.size, candidate.mtime_ns, 0, head,
            run.policy.retention_start, "partial", None))
        return
    tail = zt.tail
    if zt.error:
        run.status.codes["zstd_error"] += 1
    if tail.oversized:
        run.status.codes["oversized"] += tail.oversized
    covered = read_plan.covered_since

    def cursor_at(offset: int, state: str, session_id: str | None) -> CursorWrite:
        # Every batch writes the whole identity and the session id (plan R16).
        return CursorWrite(candidate.path_key, candidate.file_id, candidate.size,
                           candidate.mtime_ns, offset, head, covered, state, session_id)

    if session is None:
        # Line 0 was judged when it was read, skipped as too long, or the stream ended first.
        judged = bool(tail.lines) or tail.at_end or zt.error or tail.skipping or tail.oversized
        if not judged:  # the budget ran out before line 0 ended: next pass, from 0
            run.status.state = "partial"
            return
        run.status.lines_judged += 1
        run.bad += 1
        run.status.codes["no_session_meta"] += 1
        _write_cursor(run, cursor_at(0, "unreadable", None))
        return
    _lines(run, zt, read_plan.start, session, cursor_at, candidate)


def _write_cursor(run: _Pass, cursor: CursorWrite) -> None:
    try:
        store.write_cursor(run.factory, source=SOURCE, cursor=cursor, now=run.now)
    except SQLAlchemyError as exc:
        raise _Stop(db_code(exc)) from None


def _lines(run: _Pass, zt: zst_tail.ZstTail, start: int, session: CodexLine, cursor_at,
           candidate: paths.Candidate) -> None:
    tail, status, session_id = zt.tail, run.status, session.session_id
    status.codes["foreign_session"] += _name_session(candidate) != session_id
    meta, pending = SessionMeta(workspace=session.workspace), []
    if zt.error:
        final = ("unreadable", tail.offset)
    elif zt.too_large:
        status.codes["too_large"] += 1
        final = ("too_large", tail.offset)
    elif tail.at_end:  # a long line cut by the end of the stream ends it too
        final = ("ok", tail.offset)
    else:
        final = ("skipping" if tail.skipping else "partial", tail.offset)
    lines_seen = bytes_seen = joins = 0
    checked_at = time.monotonic()
    for line in tail.lines:
        if line.start == 0:  # the session_meta itself
            continue
        got = parse_line(line.data, at_file_start=False, not_before=run.policy.retention_start)
        if got.kind != "ignored":
            status.lines_judged += 1
        if got.reason:
            status.codes[got.reason] += 1
            run.bad += got.kind == "bad"
        if got.kind == "message":
            pending.append(got.message)
        lines_seen, bytes_seen, joins = lines_seen + 1, bytes_seen + len(line.data), \
            joins + got.joins
        stop = False
        if lines_seen >= STOP_CHECK_LINES or bytes_seen >= STOP_CHECK_BYTES \
                or joins >= STOP_CHECK_JOINS \
                or time.monotonic() - checked_at >= STOP_CHECK_SECONDS:
            lines_seen = bytes_seen = joins = 0
            checked_at = time.monotonic()
            stop = run.stopping.is_set()
        if len(pending) >= run.messages_left or stop:
            final = ("partial", line.end)
            break
        if len(pending) >= BATCH:
            run.write(session_id, meta, pending, cursor_at(line.end, "partial", session_id))
            pending = []
            if run.stopping.is_set():
                raise _Stop("stopping")
    run.write(session_id, meta, pending, cursor_at(final[1], final[0], session_id))
    if run.stopping.is_set():
        raise _Stop("stopping")
    if final[0] in ("partial", "skipping"):  # work left for the next pass
        status.state = "partial"


def _present(run: _Pass, listing: paths.Listing,
             cursors: dict[str, ConversationCursor]) -> set[str]:
    """Sessions present: the ids kept by the cursors of the listed files, those this pass wrote,
    and the session of each file name (a file not read yet)."""
    present: set[str] = set()
    for candidate in listing.candidates:
        kept = cursors.get(candidate.path_key)
        for found in (run.sessions.get(candidate.path_key), _name_session(candidate),
                      kept.session_external_id if kept is not None else None):
            if found:
                present.add(found)
    return present


def codex_pass(factory: sessionmaker[Session], configured_root: Path, policy: Policy, *,
               stopping: threading.Event, state: ProcessState, now: datetime,
               read_budget: int = READ_BUDGET,
               message_budget: int = MESSAGE_BUDGET) -> SourceStatus:
    """`policy` carries the quiet period (`Policy.at(..., quiet_seconds=QUIET_SECONDS)`)."""
    return run_pass(
        SOURCE, factory, configured_root, policy, stopping=stopping, state=state, now=now,
        read_budget=read_budget, message_budget=message_budget,
        list_files=lambda root: paths.iter_codex(root), plan_file=plan_zst,
        read_file=lambda *args: _file(*args), present_ids=_present, line_codes=LINE_CODES)
