"""The covered id range of Hermes (plan PR 6 §5, task 7, cases 30 to 34): catch-up of a wider
window, a narrower one, a replaced base, ids behind the cursor and a changed source list."""

import os
from datetime import timedelta

import pytest
from claude_sessions_support import NOW, migrated
from hermes_db_support import HermesDb
from hermes_pass_support import RECENT, count, cursor, ids, run
from sqlalchemy.exc import OperationalError

from nexus.conversations import store
from nexus.conversations.cursor_rules import Policy
from nexus.conversations.state import ProcessState

WEEK = Policy.at(NOW, since_days=7, retention_days=31)
MONTH = Policy.at(NOW, since_days=31, retention_days=31)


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


def history(base, n_old: int, n_recent: int) -> tuple[list[int], list[int]]:
    session = base.session()
    old = base.messages(session, n_old, start=NOW - timedelta(days=20),
                        step=timedelta(seconds=10))
    recent = base.messages(session, n_recent, start=NOW - timedelta(days=2))
    return old, recent


def test_a_wider_window_catches_up_below_once(db, base):
    old, recent = history(base, 10, 5)
    run(db, base, policy=WEEK)
    assert ids(db) == recent
    assert cursor(db) == (recent[-1], recent[0], "ok")

    status = run(db, base, policy=MONTH)

    assert status.state == "ok" and status.messages_written == 10
    assert ids(db) == old + recent
    assert cursor(db) == (recent[-1], old[0], "ok")
    assert run(db, base, policy=MONTH).lines_judged == 0


def test_a_catch_up_larger_than_the_budget_ends_in_three_passes(db, base):
    old, recent = history(base, 2500, 5)
    run(db, base, policy=WEEK)

    states = [run(db, base, policy=MONTH, message_budget=1000).state for _ in range(3)]

    assert states == ["partial", "partial", "ok"]
    assert ids(db) == old + recent
    assert db.scalar("SELECT message_count FROM conversations") == 2505


def test_a_catch_up_cut_by_a_db_error_resumes_without_hole_or_duplicate(db, base,
                                                                         monkeypatch):
    old, recent = history(base, 1200, 5)
    run(db, base, policy=WEEK)
    real = store.write_groups
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OperationalError("INSERT", {}, Exception("disk I/O error"))
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "write_groups", failing)
    status = run(db, base, policy=MONTH)
    assert (status.state, status.code) == ("interrupted", "db_error")
    monkeypatch.setattr(store, "write_groups", real)

    while cursor(db)[2] != "ok":
        run(db, base, policy=MONTH)

    assert ids(db) == old + recent
    assert cursor(db)[1] == old[0]


def test_a_narrower_window_reads_nothing_again(db, base):
    old, recent = history(base, 10, 5)
    run(db, base, policy=MONTH)

    status = run(db, base, policy=WEEK)

    assert status.lines_judged == 0
    assert cursor(db) == (recent[-1], old[0], "ok")


def test_a_replaced_base_drops_the_hermes_rows_and_reads_again(db, base, tmp_path):
    session = base.session(session_id="20261105_143022_a1b2c3")
    first = base.message(session, "user", "ancien texte", RECENT)
    state = ProcessState()
    run(db, base, state=state)
    other = HermesDb(tmp_path, folder="restauree")
    other.session(session_id=session)
    reused = other.message(session, "user", "nouveau texte", RECENT)
    assert reused == first
    other.release()
    base.release()
    os.replace(other.path, base.path)
    base.hold()

    status = run(db, base, state=state)

    assert status.codes["db_replaced"] == 1
    assert state.rebuild_pending is True
    assert db.rows("SELECT body FROM conversation_messages") == [("nouveau texte",)]
    assert count(db, "conversation_cursors") == 1


def test_ids_behind_the_cursor_keep_the_index(db, base):
    session = base.session()
    kept = base.message(session, "user", "gardé", RECENT)
    gone = base.message(session, "user", "effacé chez Hermes", RECENT)
    run(db, base)
    base.execute("DELETE FROM messages WHERE id = ?", (gone,))

    status = run(db, base)

    assert status.codes["ids_behind"] == 1
    assert ids(db) == [kept, gone]
    assert cursor(db)[0] == gone
    new = base.message(session, "user", "après", RECENT)
    assert new > gone

    run(db, base)

    assert ids(db) == [kept, gone, new]


def test_another_source_digest_reads_the_window_again_without_duplicates(db, base):
    old, recent = history(base, 3, 4)
    run(db, base)
    raw = db.raw()
    try:
        raw.execute("UPDATE conversation_cursors SET head_sha256 = ?", ("0" * 64,))
        raw.commit()
    finally:
        raw.close()

    status = run(db, base)

    assert status.lines_judged == 7
    assert ids(db) == old + recent
    assert db.scalar("SELECT message_count FROM conversations") == 7
