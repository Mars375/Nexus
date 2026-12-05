"""Presence and purge of Hermes rows (plan PR 6 §5, P8, P9; task 8, cases 39 to 43)."""

import threading
from datetime import timedelta

import pytest
from claude_sessions_support import NOW, migrated
from hermes_db_support import HermesDb
from hermes_pass_support import count, cursor, ids, run

from nexus.conversations import retention
from nexus.conversations.cursor_rules import Policy
from nexus.conversations.state import ProcessState

LATER = NOW + timedelta(days=15)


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


def purge(db, state, now, *, retention_days=31, disabled=frozenset()):
    result = retention.purge(db.factory, now=now, retention_days=retention_days,
                             disabled=disabled, state=state, stopping=threading.Event())
    assert result.complete
    return result


def missing(db) -> dict[str, bool]:
    return {external_id: since is not None for external_id, since in db.rows(
        "SELECT external_id, missing_since FROM conversations")}


def test_a_session_archived_at_hermes_goes_after_two_passes_and_24_hours(db, base):
    gone, back, kept = (base.session() for _ in range(3))
    for session in (gone, back, kept):
        base.message(session, "user", "bonjour", NOW - timedelta(hours=1))
    state = ProcessState()
    run(db, base, state=state)
    for session in (gone, back):
        base.execute("UPDATE sessions SET archived = 1 WHERE id = ?", (session,))

    run(db, base, state=state)
    assert missing(db) == {gone: False, back: False, kept: False}
    run(db, base, state=state, now=NOW + timedelta(minutes=1))
    assert missing(db) == {gone: True, back: True, kept: False}
    assert state.listed["hermes"] == frozenset({"state.db"})

    base.execute("UPDATE sessions SET archived = 0 WHERE id = ?", (back,))
    run(db, base, state=state, now=NOW + timedelta(hours=2))
    assert missing(db) == {gone: True, back: False, kept: False}

    purge(db, state, NOW + timedelta(hours=26))

    assert set(missing(db)) == {back, kept}
    assert count(db) == 2


@pytest.mark.parametrize("broken", ["idle", "incompatible"])
def test_a_pass_that_did_not_read_the_base_marks_nothing_absent(db, base, tmp_path, broken):
    session = base.session()
    base.message(session, "user", "bonjour", NOW - timedelta(hours=1))
    state = ProcessState()
    run(db, base, state=state)
    base.execute("UPDATE sessions SET archived = 1 WHERE id = ?", (session,))
    target = base
    if broken == "idle":
        base.release()
    else:
        target = HermesDb(tmp_path, folder="autre", drop=("messages.active",))

    for i in range(3):
        status = run(db, target, state=state, now=NOW + timedelta(minutes=i))
        assert status.state in ("unavailable", "incompatible")
    purge(db, state, NOW + timedelta(days=2))

    assert missing(db) == {session: False}
    assert count(db) == 1
    if target is not base:
        target.release()


def test_a_quiet_hermes_keeps_its_cursor_past_24_hours(db, base):
    base.message(base.session(), "user", "bonjour", NOW - timedelta(hours=1))
    state = ProcessState()
    run(db, base, state=state)
    later = NOW + timedelta(days=2)

    run(db, base, state=state, now=later, policy=Policy.at(later, since_days=31,
                                                           retention_days=31))
    purge(db, state, later)

    assert count(db, "conversation_cursors") == 1
    assert count(db) == 1


def two_ages(base) -> tuple[list[int], list[int]]:
    session = base.session()
    old = base.messages(session, 3, start=NOW - timedelta(days=20))
    recent = base.messages(session, 2, start=NOW - timedelta(days=2))
    return old, recent


def test_the_retention_purges_hermes_rows_and_raises_window_from_id(db, base):
    old, recent = two_ages(base)
    state = ProcessState()
    run(db, base, state=state)
    assert cursor(db)[1] == old[0]

    purge(db, state, LATER)

    assert ids(db) == recent
    assert cursor(db) == (recent[-1], recent[0], "ok")


def test_a_retention_that_purges_everything_moves_the_window_past_the_last_row(db, base):
    old, recent = two_ages(base)
    state = ProcessState()
    run(db, base, state=state)

    purge(db, state, NOW + timedelta(days=60))

    assert count(db) == 0
    assert cursor(db)[:2] == (recent[-1], recent[-1] + 1)


def test_a_wider_window_and_retention_bring_purged_rows_back(db, base):
    old, recent = two_ages(base)
    state = ProcessState()
    run(db, base, state=state)
    purge(db, state, LATER)

    wider = Policy.at(LATER, since_days=40, retention_days=40)
    run(db, base, state=state, now=LATER, policy=wider)

    assert ids(db) == old + recent
    assert cursor(db)[1] == old[0]


def test_a_wider_retention_alone_does_not_bring_them_back(db, base):
    old, recent = two_ages(base)
    state = ProcessState()
    run(db, base, state=state)
    purge(db, state, LATER)

    wider = Policy.at(LATER, since_days=31, retention_days=40)
    status = run(db, base, state=state, now=LATER, policy=wider)

    assert status.lines_judged == 0
    assert ids(db) == recent


def test_a_disabled_hermes_is_emptied_by_the_next_purge(db, base):
    base.message(base.session(), "user", "bonjour", NOW - timedelta(hours=1))
    state = ProcessState()
    run(db, base, state=state)

    purge(db, state, NOW, disabled=frozenset({"hermes"}))

    assert count(db) == count(db, "conversations") == count(db, "conversation_cursors") == 0
