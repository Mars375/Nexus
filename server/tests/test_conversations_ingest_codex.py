"""A Codex pass on a real migrated database (spec §6.3, §6.4; plan PR 3 §3.3): session key,
budgets, resumes, presence and stops. The rollouts are invented, under `tmp_path`."""

import os
import threading
from datetime import timedelta

import pytest
from claude_sessions_support import NOW, migrated, touch
from codex_sessions_support import (
    compress,
    encode,
    exchange,
    item,
    message,
    new_session,
    other,
    rollout_path,
    session_meta,
    write_rollout,
)
from conversations_support import recording, under

from nexus.conversations import ingest_codex, jsonl_tail, masking, paths, store, zst_tail
from nexus.conversations.cursor_rules import Policy
from nexus.conversations.state import ProcessState

POLICY = Policy.at(NOW, since_days=31, retention_days=31, quiet_seconds=600)


@pytest.fixture
def db(tmp_path):
    database = migrated(tmp_path)
    yield database
    database.engine.dispose()


@pytest.fixture
def root(tmp_path):
    path = tmp_path / ".codex" / "sessions"
    path.mkdir(parents=True)
    return path


def run(db, root, *, policy=POLICY, state=None, now=NOW, stopping=None, **budgets):
    return ingest_codex.codex_pass(db.factory, root, policy,
                                   stopping=stopping or threading.Event(),
                                   state=state or ProcessState(), now=now, **budgets)


def rollout(root, n=10, *, session=None, extra=(), **kwargs):
    session = session or new_session()
    return write_rollout(root, [session_meta(session), *exchange(n), *extra], session=session,
                         **kwargs), session


def count(db, table="conversation_messages") -> int:
    return db.scalar(f"SELECT count(*) FROM {table}")


def cursors(db) -> list[tuple]:
    return db.rows("SELECT state, byte_offset, session_external_id FROM conversation_cursors")


def test_a_session_is_keyed_by_its_session_meta_id_not_its_file_name(db, root):
    session = new_session()
    write_rollout(root, [session_meta(session, cwd="F:\\Projet\\Ex"), *exchange(10)],
                  session=session, name_session=new_session())

    status = run(db, root)

    assert (status.state, status.messages_written) == ("ok", 10)
    assert db.rows("SELECT source, external_id, workspace, git_branch, title, message_count "
                   "FROM conversations") == [("codex", session, "F:\\Projet\\Ex", None, None, 10)]
    assert db.rows("SELECT DISTINCT author FROM conversation_messages ORDER BY 1") == [
        ("codex",), ("unknown",)]
    assert status.codes["foreign_session"] == 1
    assert cursors(db) == [("ok", cursors(db)[0][1], session)]


def test_a_normal_mixed_rollout_is_never_degraded(db, root):
    noise = []
    for n in range(40):
        noise += [other(100 + n, "turn_context", model="m"), other(100 + n, "event_msg",
                                                                   type="agent_message"),
                  item(100 + n, "reasoning", summary=[]), item(100 + n, "function_call"),
                  other(100 + n, "token_usage_record"), other(100 + n, "world_state"),
                  other(100 + n, "compacted"), other(100 + n, "inter_agent_communication_metadata"),
                  message(100 + n, "developer", ["consignes"])]
    rollout(root, 4, extra=noise)

    status = run(db, root)

    assert status.state == "ok" and status.messages_written == 4
    assert status.lines_judged == 44 and status.codes["role"] == 40


def test_a_long_session_over_three_passes_has_no_duplicate_nor_gap(db, root):
    _, session = rollout(root, 4500)
    states = []
    for minutes in range(3):
        status = run(db, root, now=NOW + timedelta(minutes=minutes))
        states.append(status.state)

    assert states == ["partial", "partial", "ok"]
    assert count(db) == 4500 == db.scalar("SELECT message_count FROM conversations")
    assert db.scalar("SELECT count(DISTINCT external_id) FROM conversation_messages") == 4500
    assert cursors(db)[0][0] == "ok" and cursors(db)[0][2] == session


@pytest.mark.parametrize("lines", [
    [message(1, "user", ["x"])],
    [message(1, "user", ["x"]), session_meta(new_session())],
    [],
    [b'{"type": "session_meta", "payload": {"id": "pas-un-uuid"}}\n'],
])
def test_without_a_session_meta_on_line_zero_the_file_is_unreadable(db, root, lines):
    path = write_rollout(root, lines)

    first = run(db, root)
    with recording() as events:
        second = run(db, root, now=NOW + timedelta(minutes=1))

    assert count(db) == 0 and count(db, "conversations") == 0
    assert first.codes["no_session_meta"] == 1 and cursors(db)[0][0] == "unreadable"
    assert not [e for e in under(events, path) if e[0] == "open"] and second.files_read == 0


def test_a_truncated_first_line_at_the_end_of_the_stream_is_unreadable(db, root):
    write_rollout(root, [], raw=compress(b'{"type": "session_meta", "pay'))

    status = run(db, root)

    assert status.codes["no_session_meta"] == 1 and cursors(db)[0][0] == "unreadable"


def test_a_second_session_meta_later_in_the_file_is_ignored(db, root):
    _, session = rollout(root, 4, extra=[session_meta(new_session())])

    status = run(db, root)

    assert db.rows("SELECT external_id FROM conversations") == [(session,)]
    assert status.messages_written == 4 and status.lines_judged == 4


def test_a_resume_whose_line_zero_names_another_session_reads_again_from_zero(db, root):
    _, session = rollout(root, 2600)
    run(db, root)
    assert cursors(db)[0][0] == "partial"
    # Same compressed head and same identity: only line 0 can tell the cursor is not its own.
    with db.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE conversation_cursors SET session_external_id = ?",
                             (new_session(),))

    status = run(db, root, now=NOW + timedelta(minutes=1))

    # The cursor goes back to 0 at once; the next pass reads from 0 with its own budget.
    assert status.codes["session_changed"] == 1 and status.state == "partial"
    assert cursors(db) == [("partial", 0, None)]
    status = run(db, root, now=NOW + timedelta(minutes=2))
    assert status.reads_from_zero == 1 and status.codes["session_changed"] == 0
    assert cursors(db)[0][2] == session
    assert db.rows("SELECT external_id FROM conversations") == [(session,)]


def test_a_session_change_found_with_the_budget_spent_still_rewinds_the_cursor(db, root):
    # Review of PR 3: rereading from 0 in the same pass, with the budget the resume spent,
    # left the cursor where it was, so every pass burnt its budget on the same resume.
    session = new_session()
    write_rollout(root, [session_meta(session), *exchange(2600, body="mot " * 600)],
                  session=session)
    run(db, root)  # 2000 messages: about 1.5 MiB are left after the cursor
    assert cursors(db)[0][0] == "partial" and cursors(db)[0][1] > 0
    with db.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE conversation_cursors SET session_external_id = ?",
                             (new_session(),))

    # The resume read alone spends the whole budget of this pass.
    status = run(db, root, now=NOW + timedelta(minutes=1), read_budget=1 << 20)

    assert status.codes["session_changed"] == 1
    assert cursors(db) == [("partial", 0, None)]
    later = NOW + timedelta(minutes=2)
    for step in range(200):
        status = run(db, root, now=later + timedelta(minutes=step))
        if cursors(db)[0][0] == "ok":
            break
    assert cursors(db)[0][0] == "ok" and cursors(db)[0][2] == session
    assert status.codes["session_changed"] == 0


def test_a_resume_of_the_same_session_keeps_its_workspace(db, root):
    _, session = rollout(root, 2600)
    run(db, root)
    with db.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE conversations SET workspace = NULL")

    status = run(db, root, now=NOW + timedelta(minutes=1))

    assert status.reads_from_zero == 0 and count(db) == 2600
    assert db.scalar("SELECT workspace FROM conversations") == "F:\Projet\Ex"


def test_one_session_over_two_files_is_one_conversation(db, root):
    session = new_session()
    write_rollout(root, [session_meta(session), *exchange(6)], session=session)
    second = rollout_path(root, session, day=("2026", "11", "26"))
    second.parent.mkdir(parents=True)
    later = [message(4, "user", ["autre texte"]), *exchange(4, first=7)]
    second.write_bytes(compress(b"".join(encode(x) for x in [session_meta(session), *later])))
    touch(second, NOW - timedelta(hours=2))

    run(db, root)

    assert count(db, "conversations") == 1 and count(db) == 10
    assert db.scalar("SELECT body FROM conversation_messages WHERE external_id = '4'") == (
        "message 3")


def test_presence_keeps_every_present_session(db, root):
    rollout(root, 2, name_session=new_session())
    state = ProcessState()
    for minutes in range(3):
        run(db, root, state=state, now=NOW + timedelta(minutes=minutes))

    assert db.rows("SELECT missing_since FROM conversations") == [(None,)]
    assert state.listed["codex"]


def test_a_session_gone_from_two_complete_listings_is_marked_missing(db, root):
    path, _ = rollout(root, 2)
    state = ProcessState()
    run(db, root, state=state)
    path.unlink()
    for minutes in (1, 2):
        run(db, root, state=state, now=NOW + timedelta(minutes=minutes))

    assert db.scalar("SELECT missing_since FROM conversations") is not None


def test_the_descriptor_is_closed_before_any_masking(db, root, monkeypatch):
    rollout(root, 4)
    events, real_open, real_close = [], paths.open_candidate, os.close
    real_redact = masking.redact

    def open_candidate(candidate):
        fd = real_open(candidate)
        events.append(("open", fd))
        return fd

    def close(fd):
        events.append(("close", fd))
        return real_close(fd)

    def redact(text):
        events.append(("redact", None))
        return real_redact(text)

    monkeypatch.setattr(paths, "open_candidate", open_candidate)
    monkeypatch.setattr(os, "close", close)
    monkeypatch.setattr(masking, "redact", redact)
    run(db, root)

    fd = next(fd for kind, fd in events if kind == "open")
    closed = events.index(("close", fd))
    first_redact = events.index(("redact", None))
    assert closed < first_redact


def test_a_too_large_file_keeps_what_was_read_and_is_never_opened_again(db, root, monkeypatch):
    path, _ = rollout(root, 200)
    monkeypatch.setattr(zst_tail, "CAP", len(zst_tail.zstandard.ZstdDecompressor().decompress(
        path.read_bytes())) // 2)
    calls = []
    real = zst_tail.read_zst
    monkeypatch.setattr(zst_tail, "read_zst", lambda *a, **k: calls.append(1) or real(*a, **k))

    first = run(db, root)
    run(db, root, now=NOW + timedelta(minutes=1))

    assert first.state == "ok" and 0 < count(db) < 200
    assert cursors(db)[0][0] == "too_large" and calls == [1]


def test_a_zstd_error_keeps_the_lines_before_it_and_is_unreadable(db, root):
    session = new_session()
    body = b"".join(encode(x) for x in [session_meta(session), *exchange(3000)])
    write_rollout(root, [], raw=compress(body) + b"not zstd" * 10, session=session)

    status = run(db, root, message_budget=10_000)

    assert status.codes["zstd_error"] == 1 and 0 < count(db) <= 3000
    assert cursors(db)[0][0] == "unreadable"


def test_a_stop_during_long_lines_is_seen_within_the_byte_bound(db, root, monkeypatch):
    long_text = "mot " * 40_000  # 160 KB per message: two of them pass 256 KiB
    rollout(root, 0, extra=[message(i, "assistant", [long_text]) for i in range(1, 40)])
    stopping, real = threading.Event(), ingest_codex.parse_line
    seen = []

    def parse_then_stop(*args, **kwargs):
        seen.append(1)
        stopping.set()
        return real(*args, **kwargs)

    monkeypatch.setattr(ingest_codex, "parse_line", parse_then_stop)
    status = run(db, root, stopping=stopping)

    assert status.state == "interrupted" and len(seen) <= 1 + 3


def test_a_stop_during_many_joins_is_seen_within_the_join_bound(db, root, monkeypatch):
    rollout(root, 0, extra=[message(i, "assistant", ["a", "b", "c"]) for i in range(1, 150)])
    stopping, real = threading.Event(), ingest_codex.parse_line
    seen = []

    def parse_then_stop(*args, **kwargs):
        seen.append(1)
        stopping.set()
        return real(*args, **kwargs)

    monkeypatch.setattr(ingest_codex, "parse_line", parse_then_stop)
    monkeypatch.setattr(ingest_codex, "STOP_CHECK_SECONDS", 3600)
    status = run(db, root, stopping=stopping)

    assert status.state == "interrupted" and len(seen) <= 1 + 25


def test_a_recent_file_is_not_opened(db, root):
    path, _ = rollout(root, 2, mtime=NOW - timedelta(minutes=5))

    with recording() as events:
        status = run(db, root)

    assert not under(events, path) and status.codes["recent"] == 1
    assert count(db, "conversation_cursors") == 0


def test_busy_cursors_interrupt_the_pass_without_presence(db, root, monkeypatch):
    from sqlalchemy.exc import OperationalError
    rollout(root, 2)
    state = ProcessState()

    def locked(*_a, **_k):
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(store, "load_cursors", locked)
    status = run(db, root, state=state)

    assert (status.state, status.code) == ("interrupted", "db_busy")
    assert "codex" not in state.listed


def test_half_bad_lines_degrade_a_pass(db, root):
    bad = [b"{pas du json\n"] * 12
    rollout(root, 12, extra=bad)

    assert run(db, root).state == "degraded"


def test_an_oversized_line_is_skipped_and_the_rest_read(db, root, monkeypatch):
    monkeypatch.setattr(jsonl_tail, "LINE_MAX", 4 << 10)
    rollout(root, 4, extra=[message(50, "user", ["x" * (8 << 10)]), *exchange(2, first=60)])

    status = run(db, root)

    assert (status.state, status.codes["oversized"], count(db)) == ("ok", 1, 6)


def test_an_oversized_line_zero_is_unreadable(db, root, monkeypatch):
    monkeypatch.setattr(jsonl_tail, "LINE_MAX", 4 << 10)
    session = new_session()
    write_rollout(root, [session_meta(session, cwd="x" * (8 << 10)), *exchange(4)],
                  session=session)

    status = run(db, root)

    assert status.codes["no_session_meta"] == 1 and count(db) == 0
    assert cursors(db)[0][0] == "unreadable"


def test_a_busy_batch_interrupts_the_pass_and_keeps_the_committed_one(db, root, monkeypatch):
    from sqlalchemy.exc import OperationalError
    rollout(root, 1200)
    real, calls = store.write_batch, []

    def second_busy(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "write_batch", second_busy)
    state = ProcessState()
    status = run(db, root, state=state)

    assert (status.state, status.code) == ("interrupted", "db_busy")
    assert count(db) == 500 and "codex" not in state.listed
    monkeypatch.setattr(store, "write_batch", real)
    run(db, root, now=NOW + timedelta(minutes=1))
    assert count(db) == 1200


def test_a_rollout_replaced_between_its_listing_and_its_open_is_refused(db, root, monkeypatch):
    path, _ = rollout(root, 4)
    other_file = path.with_name("autre.tmp")
    other_file.write_bytes(path.read_bytes())
    real = paths.iter_codex

    def listed_then_replaced(found_root):
        listing = real(found_root)
        os.replace(other_file, path)  # same name, same bytes, another file
        return listing

    monkeypatch.setattr(paths, "iter_codex", listed_then_replaced)
    status = run(db, root)

    assert status.codes["substituted"] == 1 and status.files_read == 0
    assert count(db) == 0 and count(db, "conversation_cursors") == 0
