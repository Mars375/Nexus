"""A Hermes pass on a real migrated `nexus.db` and an invented `state.db` (plan PR 6 §5, task 7):
refusals, read-only statements, cursor, forward reads, budgets, stops and errors."""

import os
import sqlite3
import threading
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

import pytest
from claude_sessions_support import NOW, migrated
from hermes_db_support import HermesDb
from hermes_pass_support import RECENT, count, cursor, ids, run
from sqlalchemy.exc import OperationalError

from nexus.conversations import ingest_hermes, read_hermes, store
from nexus.conversations.state import ProcessState


@pytest.fixture
def db(tmp_path):
    database = migrated(tmp_path)
    yield database
    database.engine.dispose()


@pytest.fixture
def base(tmp_path):
    made = HermesDb(tmp_path)
    yield made
    made.release()


def test_a_first_pass_reads_the_window_and_writes_the_cursor(db, base):
    session = base.session(title="Essai", cwd="F:\\Projet\\Ex")
    base.message(session, "user", "question", RECENT)
    last = base.message(session, "assistant", "réponse", RECENT + timedelta(seconds=1))

    status = run(db, base)

    assert (status.state, status.code, status.messages_written) == ("ok", None, 2)
    assert db.rows("SELECT source, external_id, channel, title, workspace, message_count "
                   "FROM conversations") == [("hermes", session, "cli", "Essai",
                                              "F:\\Projet\\Ex", 2)]
    assert db.rows("SELECT role, author FROM conversation_messages ORDER BY at") == [
        ("user", "unknown"), ("assistant", "helios")]
    assert cursor(db) == (last, last - 1, "ok")


def test_an_idle_base_is_unavailable_and_left_alone(db, base):
    base.message(base.session(), "user", "bonjour", RECENT)
    base.release()
    names = sorted(os.listdir(base.dir))
    state = ProcessState()

    status = run(db, base, state=state)

    assert (status.state, status.code) == ("unavailable", "hermes_idle")
    assert sorted(os.listdir(base.dir)) == names
    assert cursor(db) is None and "hermes" not in state.listed


def test_a_refused_root_is_unavailable(db, tmp_path):
    other = HermesDb(tmp_path, folder="ailleurs", held=False)
    os.link(other.path, tmp_path / "copy.db")

    status = run(db, other)

    assert (status.state, status.code) == ("unavailable", "root_hard_linked")


def test_an_identity_changed_at_the_connection_is_unavailable(db, base, monkeypatch):
    real = read_hermes.os.lstat
    seen = Counter()

    def lstat(path, *args, **kwargs):
        info = real(path, *args, **kwargs)
        if str(path).endswith("state.db"):
            seen["db"] += 1
            if seen["db"] >= 4:  # check_root twice, the pass once, then the connection
                return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino + 1,
                                       st_nlink=1, st_mode=info.st_mode, st_size=0,
                                       st_mtime_ns=0)
        return info

    monkeypatch.setattr(read_hermes.os, "lstat", lstat)
    status = run(db, base)

    assert (status.state, status.code) == ("unavailable", "root_substituted")


@pytest.mark.parametrize("dropped", ["messages.display_kind", "sessions.hidden",
                                     "messages.active"])
def test_a_missing_column_is_incompatible_and_marks_nothing(db, tmp_path, dropped):
    good = HermesDb(tmp_path, folder="avant")
    session = good.session()
    good.message(session, "user", "bonjour", RECENT)
    state = ProcessState()
    run(db, good, state=state)
    good.release()
    assert count(db, "conversations") == 1
    kept = db.rows("SELECT file_id, last_row_id, window_from_id, updated_at "
                   "FROM conversation_cursors")
    broken = HermesDb(tmp_path, folder="apres", drop=(dropped,))
    state.listed.clear()

    for _ in range(3):
        status = run(db, broken, state=state)
        assert (status.state, status.code) == ("incompatible", "schema_columns")

    broken.release()
    assert "hermes" not in state.listed
    assert db.rows("SELECT missing_since FROM conversations") == [(None,)]
    assert db.rows("SELECT file_id, last_row_id, window_from_id, updated_at "
                   "FROM conversation_cursors") == kept


def test_a_whole_pass_emits_read_only_statements(db, base, monkeypatch):
    statements: list[str] = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    session = base.session()
    base.messages(session, 30, start=RECENT)
    monkeypatch.setattr(read_hermes.sqlite3, "connect", connect)

    run(db, base, message_budget=10)

    assert statements
    for sql in statements:
        upper = " ".join(sql.split()).upper()
        assert upper.startswith(("SELECT ", "PRAGMA ")), sql
        if upper.startswith("PRAGMA "):
            assert upper.split()[1].split("(")[0].split("=")[0] in (
                "QUERY_ONLY", "BUSY_TIMEOUT", "TABLE_INFO"), sql
        for word in ("INSERT", "UPDATE", "DELETE", "JOURNAL_MODE", "WAL_CHECKPOINT",
                     "SCHEMA_VERSION", "SQLITE_SEQUENCE", "*"):
            assert word not in upper, sql
        tables = {w for w in upper.replace(",", " ").split() if w in (
            "SESSIONS", "MESSAGES")}
        assert tables <= {"SESSIONS", "MESSAGES"}


def test_an_empty_window_reads_nothing_then_follows_new_messages(db, base):
    session = base.session()
    old = base.message(session, "user", "ancien", NOW - timedelta(days=40))

    status = run(db, base)

    assert (status.state, count(db)) == ("ok", 0)
    assert cursor(db) == (old, old + 1, "ok")
    new = base.message(session, "user", "nouveau", RECENT)

    run(db, base)

    assert ids(db) == [new]
    assert cursor(db) == (new, old + 1, "ok")


def test_an_empty_table_puts_the_cursor_at_zero(db, base):
    run(db, base)

    assert cursor(db) == (0, 1, "ok")


def test_a_first_pass_starts_at_the_window_not_before(db, base):
    session = base.session()
    base.message(session, "user", "hors fenêtre", NOW - timedelta(days=35))
    first = base.message(session, "user", "dans la fenêtre", NOW - timedelta(days=3))
    base.message(session, "assistant", "récent", RECENT)

    run(db, base)

    assert ids(db) == [first, first + 1]
    assert cursor(db)[1] == first


def test_an_old_row_above_the_window_start_is_skipped_and_passed(db, base):
    session = base.session()
    first = base.message(session, "user", "récent", RECENT)
    old = base.message(session, "user", "vieux, id élevé", NOW - timedelta(days=60))

    status = run(db, base)

    assert ids(db) == [first]
    assert status.codes["old"] == 1
    assert cursor(db)[0] == old
    assert run(db, base).lines_judged == 0


def test_the_message_budget_spreads_a_long_history_over_passes(db, base):
    session = base.session()
    made = base.messages(session, 5000, start=NOW - timedelta(days=2),
                         step=timedelta(seconds=10))

    states = [run(db, base).state for _ in range(3)]

    assert states == ["partial", "partial", "ok"]
    assert ids(db) == made
    assert db.scalar("SELECT message_count FROM conversations") == 5000


def test_the_read_budget_spreads_large_messages_over_passes(db, base):
    session = base.session()
    made = base.messages(session, 300, start=NOW - timedelta(days=1),
                         text="{i} " + "x" * 10_000)

    passes = 0
    while cursor(db) is None or cursor(db)[2] != "ok":
        run(db, base, read_budget=1 << 20)
        passes += 1
        assert passes < 10

    assert passes >= 3
    assert ids(db) == made


def test_a_db_error_between_two_batches_loses_nothing(db, base, monkeypatch):
    session = base.session()
    made = base.messages(session, 1200, start=NOW - timedelta(days=1))
    real = store.write_groups
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OperationalError("INSERT", {}, Exception("disk I/O error"))
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "write_groups", failing)
    status = run(db, base)

    assert (status.state, status.code) == ("interrupted", "db_error")
    assert count(db) == 500
    monkeypatch.setattr(store, "write_groups", real)

    assert run(db, base).state == "ok"
    assert ids(db) == made


def test_rows_added_during_the_pass_wait_for_the_next(db, base, monkeypatch):
    session = base.session()
    made = base.messages(session, 1000, start=NOW - timedelta(days=1))
    real = store.write_groups
    added = []

    def adding(*args, **kwargs):
        real(*args, **kwargs)
        if not added:
            added.append(base.message(session, "user", "pendant", RECENT))

    monkeypatch.setattr(store, "write_groups", adding)
    run(db, base)
    assert ids(db) == made

    monkeypatch.setattr(store, "write_groups", real)
    run(db, base)

    assert ids(db) == [*made, *added]


def test_rows_not_kept_past_the_cursor_move_it_to_the_horizon(db, base):
    session = base.session()
    base.message(session, "user", "lu", RECENT)
    run(db, base)
    tool = [base.message(session, "tool", "sortie", RECENT) for _ in range(3)]

    run(db, base)

    assert cursor(db)[0] == tool[-1]
    assert run(db, base).lines_judged == 0


def test_a_stop_during_parsing_interrupts_and_keeps_committed_batches(db, base, monkeypatch):
    session = base.session()
    base.messages(session, 1200, start=NOW - timedelta(days=1))
    stopping = threading.Event()
    real = store.write_groups

    def stop_after(*args, **kwargs):
        real(*args, **kwargs)
        stopping.set()

    monkeypatch.setattr(store, "write_groups", stop_after)
    monkeypatch.setattr(ingest_hermes, "STOP_CHECK_ROWS", 50)
    status = run(db, base, stopping=stopping)

    assert (status.state, status.code) == ("interrupted", "stopping")
    assert count(db) == 500
    base.release()
    os.replace(base.path, base.dir / "state.old")  # the connection is closed


def test_a_base_held_exclusively_is_busy_and_loses_nothing(db, base, monkeypatch):
    session = base.session()
    base.message(session, "user", "avant", RECENT)
    run(db, base)
    # Hermes's own writer, already on the `-shm`, takes an exclusive lock by writing
    # (`BEGIN EXCLUSIVE` alone does not block a WAL reader).
    base.execute("PRAGMA locking_mode=EXCLUSIVE")
    base.message(session, "user", "pendant", RECENT)
    monkeypatch.setattr(read_hermes, "BUSY_TIMEOUT_MS", 50)
    try:
        status = run(db, base)
    finally:
        base.release()
        base.hold()

    assert (status.state, status.code) == ("interrupted", "hermes_busy")
    assert count(db) == 1
    assert run(db, base).state == "ok"
    assert count(db) == 2


def test_another_sqlite_error_is_hermes_error(db, base, monkeypatch):
    base.message(base.session(), "user", "bonjour", RECENT)

    def broken(*args, **kwargs):
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(read_hermes, "fetch", broken)
    status = run(db, base)

    assert (status.state, status.code) == ("interrupted", "hermes_error")
    assert cursor(db) is None


def test_bad_rows_are_counted_and_degrade_the_source(db, base):
    session = base.session()
    for _ in range(25):
        base.message(session, "user", content_hex="ff", at=RECENT)
    base.message(session, "user", "lu", RECENT)

    status = run(db, base)

    assert status.codes["utf8"] == 25 and status.lines_judged == 26
    assert status.state == "degraded"
    assert count(db) == 1
