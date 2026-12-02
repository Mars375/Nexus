"""One pass over the Claude Code sessions (spec §6.1, §6.2, §6.4, §6.6; plan PR 2 §5.6).

The root is checked again at each pass (decision M4 of the PR 1), the files are taken most
recent first under a budget of 8 MiB read and 2 000 messages written per pass, and each file is
opened, read and closed before its lines are parsed and masked (plan A1). The pass itself is
the shared driver of `passes`. Logs carry fixed codes and counts only: never a path, a slug, a
session id, a content, `str(exc)` nor a traceback.
"""

from __future__ import annotations

import hashlib
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from nexus.conversations import paths
from nexus.conversations.cursor_rules import Plan, Policy, plan
from nexus.conversations.jsonl_tail import HEAD_BYTES, Tail, head_bytes, read_tail
from nexus.conversations.models import ConversationCursor
from nexus.conversations.parse_claude import parse_line
from nexus.conversations.passes import _Pass, _Stop, run_pass
from nexus.conversations.state import CursorWrite, ProcessState, SessionMeta, SourceStatus

SOURCE = "claude-code"
READ_BUDGET = 8 << 20
MESSAGE_BUDGET = 2000
BATCH = 500
STOP_CHECK_LINES = 200
# Every fixed code a pass can count (the codes of `paths` come on top).
LINE_CODES = frozenset({
    "utf8", "json", "not_object", "field", "sidechain", "meta", "origin", "tool_result",
    "synthetic", "old", "empty", "oversized",
})
CODES = LINE_CODES | {"foreign_session", "substituted", "file_unreadable", "db_busy",
                      "db_error"}


def _read(candidate: paths.Candidate, cursor: ConversationCursor | None, decided: Plan,
          policy: Policy, budget: int) -> tuple[Tail, str, datetime, bool, int]:
    """Open, read and close; parsing and masking happen after the descriptor is closed.
    The last value counts the head bytes the tail does not cover: they are in the budget."""
    start, skipping, covered = decided.start, decided.skipping, decided.covered_since
    kept_size = min(HEAD_BYTES, (cursor.size or 0) if cursor is not None else 0)
    head_size = min(HEAD_BYTES, candidate.size)
    with paths.opened(candidate) as fd:
        # One snapshot of the head, taken before the tail: the digest compared and the digest
        # kept describe the same bytes, so a rewrite in place during the read is caught by the
        # next pass instead of being kept as the reference.
        data = head_bytes(fd, max(kept_size, head_size))
        if decided.check_head and cursor is not None:
            kept = hashlib.sha256(data[:kept_size]).hexdigest()
            if kept != cursor.head_sha256:  # replaced in place: read again from 0
                start, skipping, covered = 0, False, policy.retention_start
        extra = min(len(data), start)  # head bytes before `start`, which the tail skips
        tail = read_tail(fd, start=start, end=candidate.size, budget=max(0, budget - extra),
                         skipping=skipping)
    return tail, hashlib.sha256(data[:head_size]).hexdigest(), covered, start == 0, extra


def _file(run: _Pass, candidate: paths.Candidate, cursor: ConversationCursor | None,
          decided: Plan) -> None:
    try:
        tail, head, covered, from_zero, extra = _read(candidate, cursor, decided, run.policy,
                                                      run.read_left)
    except paths.SourceRefused:
        run.status.codes["substituted"] += 1
        return
    except OSError:
        run.status.codes["file_unreadable"] += 1
        return
    status = run.status
    status.files_read += 1
    status.bytes_read += tail.read + extra
    status.reads_from_zero += from_zero
    run.read_left -= tail.read + extra
    if tail.oversized:
        status.codes["oversized"] += tail.oversized

    def cursor_at(offset: int, state: str) -> CursorWrite:
        # Every batch writes the whole identity, intermediate ones included (plan R16).
        return CursorWrite(candidate.path_key, candidate.file_id, candidate.size,
                           candidate.mtime_ns, offset, head, covered, state)

    stem = candidate.path.name.removesuffix(".jsonl")
    meta, pending = SessionMeta(), []
    final = ("skipping" if tail.skipping else "ok" if tail.at_end else "partial", tail.offset)
    for n, line in enumerate(tail.lines, start=1):
        got = parse_line(line.data, at_file_start=line.start == 0, stem=stem,
                         not_before=run.policy.retention_start)
        if got.kind != "ignored" and got.kind != "title":
            status.lines_judged += 1
        if got.reason:
            status.codes[got.reason] += 1
            run.bad += got.kind == "bad"
        if got.kind == "title":
            meta = meta.merge(title=got.title, title_kind=got.title_kind)
        elif got.kind == "message":
            pending.append(got.message)
            meta = meta.merge(workspace=got.workspace, git_branch=got.git_branch)
            status.codes["foreign_session"] += got.session_id_differs
        out_of_messages = len(pending) >= run.messages_left
        stop = n % STOP_CHECK_LINES == 0 and run.stopping.is_set()
        if out_of_messages or stop:
            final = ("partial", line.end)
            break
        if len(pending) >= BATCH:
            run.write(stem, meta, pending, cursor_at(line.end, "partial"))
            meta, pending = SessionMeta(title=meta.title, title_kind=meta.title_kind), []
            if run.stopping.is_set():
                raise _Stop("stopping")
    run.write(stem, meta, pending, cursor_at(final[1], final[0]))
    if run.stopping.is_set():
        raise _Stop("stopping")
    if final[0] == "partial" or not tail.at_end:  # work left for the next pass
        status.state = "partial"


def _present(_run: _Pass, listing: paths.Listing, _cursors: dict) -> set[str]:
    return {c.path.name.removesuffix(".jsonl") for c in listing.candidates}


def claude_pass(factory: sessionmaker[Session], configured_root: Path, policy: Policy, *,
                stopping: threading.Event, state: ProcessState, now: datetime,
                read_budget: int = READ_BUDGET,
                message_budget: int = MESSAGE_BUDGET) -> SourceStatus:
    # Callbacks resolve the module names at call time: tests replace them.
    return run_pass(
        SOURCE, factory, configured_root, policy, stopping=stopping, state=state, now=now,
        read_budget=read_budget, message_budget=message_budget,
        list_files=lambda root: paths.iter_claude(root), plan_file=plan,
        read_file=lambda *args: _file(*args), present_ids=_present, line_codes=LINE_CODES)
