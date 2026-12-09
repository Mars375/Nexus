"""The guarded writes of an outgoing chat message (plan lot 2 PR 3, G14, G16, G20; cases C3 to
C10). Each write is its own transaction opened by the guarded `UPDATE`; a competing write is
committed for real between the read that decided and the write (like
`test_a_replay_that_wins_between_the_two_reads_is_a_200`)."""

import threading
from datetime import UTC, datetime, timedelta, timezone

import pytest
from chats_support import (
    chat_settings,
    forbid_processes,
    matches,
    new_thread,
    raw,
    scalar,
    secret,
    seed_out,
    thread_id,
)
from sqlalchemy import text

from nexus.chats import turns
from nexus.chats.gateway_shapes import Page, Receipt
from nexus.chats.models import STATES, ChatMessage
from nexus.chats.turn_rows import Conclusion, Reply, attribute, conclude

SID = "20261208_101500_a1b2c3"
AID = "adm-1"
# The hour of the autumn fall-back in Paris, with microseconds (checklist §7).
FOLD = datetime(2026, 10, 25, 2, 15, 0, 123456, tzinfo=timezone(timedelta(hours=1)))


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def session_of(client):
    return client.app.state.sessionmaker()


def run(client, write, *args, **kwargs):
    with session_of(client) as session:
        return write(session, *args, **kwargs)


def message(client, message_id) -> dict:
    with session_of(client) as session:
        row = session.execute(text("SELECT * FROM chat_messages WHERE id = :id"),
                              {"id": message_id}).mappings().first()
    return dict(row) if row else None


def thread_row(client, chat) -> dict:
    with session_of(client) as session:
        return dict(session.execute(text("SELECT * FROM chat_threads WHERE id = :id"),
                                    {"id": thread_id(chat)}).mappings().first())


def incoming(client) -> list[ChatMessage]:
    with session_of(client) as session:
        return list(session.query(ChatMessage).filter_by(direction="in")
                    .order_by(ChatMessage.id).all())


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


# --- C3 to C5: take ------------------------------------------------------------------------------


def test_take_is_one_conditional_transaction(client):
    chat = new_thread(client)
    sent = seed_out(client, chat, "queued")
    taken = run(client, turns.take, sent, cursor="c-1", session_id=SID, profile="default")
    assert taken == turns.Taken("submitting")
    row = message(client, sent)
    assert row["state"] == "submitting" and row["state_code"] is None
    assert row["submitted_at"] is not None and row["settled_at"] is None
    thread = thread_row(client, chat)
    assert (thread["transcript_cursor"], thread["hermes_session_id"],
            thread["hermes_profile"]) == ("c-1", SID, "default")


@pytest.mark.parametrize("state", ["failed", "submitting", "unknown", "abandoned"])
def test_take_finds_nothing_once_the_message_moved(client, state):
    chat = new_thread(client)
    raw(client, "UPDATE chat_threads SET transcript_cursor = 'old' WHERE id = :id",
        id=thread_id(chat))
    sent = seed_out(client, chat, state, code="gateway_down" if state == "failed" else None)
    before = message(client, sent)
    taken = run(client, turns.take, sent, cursor="new", session_id=SID, profile="default")
    assert taken == turns.Taken("gone")
    assert message(client, sent) == before
    thread = thread_row(client, chat)
    assert thread["transcript_cursor"] == "old" and thread["hermes_session_id"] is None


def test_take_of_a_deleted_message_writes_nothing(client):
    chat = new_thread(client)
    sent = seed_out(client, chat, "queued")
    raw(client, "DELETE FROM chat_threads WHERE id = :id", id=thread_id(chat))
    assert run(client, turns.take, sent, cursor="c", session_id=SID,
               profile="default") == turns.Taken("gone")
    assert scalar(client, "SELECT count(*) FROM chat_threads") == 0


def test_take_session_id_conflict(client):
    other = new_thread(client)
    raw(client, "UPDATE chat_threads SET hermes_session_id = :sid WHERE id = :id",
        sid=SID, id=thread_id(other))
    chat = new_thread(client)
    raw(client, "UPDATE chat_threads SET transcript_cursor = 'old' WHERE id = :id",
        id=thread_id(chat))
    sent = seed_out(client, chat, "queued")
    taken = run(client, turns.take, sent, cursor="new", session_id=SID, profile="default")
    assert taken == turns.Taken("failed", "gateway_session_id")
    row = message(client, sent)
    assert (row["state"], row["state_code"]) == ("failed", "gateway_session_id")
    assert row["submitted_at"] is None and row["settled_at"] is not None
    thread = thread_row(client, chat)
    assert thread["transcript_cursor"] == "old" and thread["hermes_session_id"] is None


@pytest.mark.parametrize(("held", "code"), [
    ({"hermes_session_id": "20261201_090000_ffffff", "hermes_profile": "default"},
     "gateway_session_id"),
    ({"hermes_session_id": SID, "hermes_profile": "work"}, "profile_changed"),
    ({"hermes_profile": "work"}, "profile_changed"),
])
def test_take_refused_by_the_thread(client, held, code):
    chat = new_thread(client)
    sets = ", ".join(f"{column} = :{column}" for column in held)
    raw(client, f"UPDATE chat_threads SET {sets}, transcript_cursor = 'old' WHERE id = :id",
        id=thread_id(chat), **held)
    sent = seed_out(client, chat, "queued")
    taken = run(client, turns.take, sent, cursor="new", session_id=SID, profile="default")
    assert taken == turns.Taken("failed", code)
    assert (message(client, sent)["state"], message(client, sent)["state_code"]) == (
        "failed", code)
    thread = thread_row(client, chat)
    assert thread["transcript_cursor"] == "old"
    assert {column: thread[column] for column in held} == held


def test_take_sets_profile_with_new_session(client):
    fresh, known = new_thread(client), new_thread(client)
    raw(client, "UPDATE chat_threads SET hermes_session_id = :sid, hermes_profile = 'default' "
        "WHERE id = :id", sid=SID, id=thread_id(known))
    first = seed_out(client, fresh, "queued")
    second = seed_out(client, known, "queued")
    run(client, turns.take, first, cursor=None, session_id="20261208_111500_000001",
        profile="default")
    run(client, turns.take, second, cursor="c-2", session_id=SID, profile="default")
    assert thread_row(client, fresh)["hermes_profile"] == "default"
    assert thread_row(client, fresh)["transcript_cursor"] is None
    known_row = thread_row(client, known)
    assert (known_row["hermes_session_id"], known_row["hermes_profile"],
            known_row["transcript_cursor"]) == (SID, "default", "c-2")


# --- C6: every guarded write needs its expected state --------------------------------------------


def answered() -> Conclusion:
    return Conclusion("answered", None, 10, (Reply(11, "OK", False, False),))


WRITES = {
    "queued": lambda s, m: turns.fail_queued(s, m, "gateway_down"),
    "submitting": lambda s, m: turns.admit(s, m, AID),
    "submitting_lost": lambda s, m: turns.after_frame(s, m, "unknown", "submit_lost"),
    "admitted": lambda s, m: turns.wait_unknown(s, m, AID, "reply_timeout"),
    "admitted_settle": lambda s, m: turns.settle(s, m, "admitted", AID, answered()),
    "unknown": lambda s, m: turns.abandon(s, m),
}
CASES = [(name, state) for name in WRITES for state in STATES
         if state not in ("received", name.split("_")[0])] + [
         (name, "received") for name in WRITES]


@pytest.mark.parametrize(("name", "state"), CASES)
def test_guarded_writes_need_the_expected_state(client, name, state):
    chat = new_thread(client)
    direction = "in" if state == "received" else "out"
    sent = seed_out(client, chat, state, direction=direction,
                    admission_id=AID if direction == "out" else None)
    before = message(client, sent)
    assert not run(client, WRITES[name], sent)
    assert message(client, sent) == before
    assert len(incoming(client)) == (1 if direction == "in" else 0)


@pytest.mark.parametrize("name", ["admitted", "admitted_settle"])
def test_the_waiter_writes_only_its_admission(client, name):
    sent = seed_out(client, new_thread(client), "admitted", admission_id="adm-autre")
    before = message(client, sent)
    assert not run(client, WRITES[name], sent)
    assert message(client, sent) == before and incoming(client) == []


@pytest.mark.parametrize("name", list(WRITES))
def test_guarded_writes_move_their_expected_state(client, name):
    state = name.split("_")[0]
    sent = seed_out(client, new_thread(client), state, admission_id=AID,
                    code="reply_timeout" if state == "unknown" else None)
    assert run(client, WRITES[name], sent)
    assert message(client, sent)["state"] != state


def test_failed_and_unknown_after_the_frame(client):
    chat = new_thread(client)
    lost = seed_out(client, chat, "submitting")
    assert run(client, turns.after_frame, lost, "unknown", "gateway_refused")
    row = message(client, lost)
    assert (row["state"], row["state_code"], row["settled_at"]) == (
        "unknown", "gateway_refused", None)
    refused = seed_out(client, new_thread(client), "submitting")
    assert run(client, turns.after_frame, refused, "failed", "gateway_down")
    assert message(client, refused)["settled_at"] is not None
    with pytest.raises(ValueError):
        run(client, turns.after_frame, refused, "failed", "submit_lost")


def test_admit_keeps_the_admission(client, monkeypatch):
    monkeypatch.setattr(turns, "now", lambda: FOLD)
    sent = seed_out(client, new_thread(client), "submitting")
    assert run(client, turns.admit, sent, AID)
    row = message(client, sent)
    assert (row["state"], row["admission_id"]) == ("admitted", AID)
    assert utc(row["admitted_at"]) == FOLD.astimezone(UTC)


# --- C7 to C9: the final write -------------------------------------------------------------------


def seeded_turn(client, state="admitted", code="reply_timeout"):
    chat = new_thread(client)
    sent = seed_out(client, chat, state, body="Réponds OK", admission_id=AID,
                    code=code if state == "unknown" else None)
    return chat, sent


def counts(client, chat) -> tuple:
    thread = thread_row(client, chat)
    return thread["message_count"], thread["last_message_at"]


def test_settle_writes_nothing_after_a_gesture(client, monkeypatch):
    chat, sent = seeded_turn(client)
    token = secret()
    done = conclude(Receipt("terminal", "completed", 1), attribute([Page(
        ({"row_kind": "message", "row_id": 1, "role": "user", "text": "Réponds OK"},
         {"row_kind": "message", "row_id": 2, "role": "assistant", "text": f"zqlate {token}"}),
        "c", False)], "Réponds OK"))
    before = counts(client, chat)
    real = turns.now
    calls = []

    def gesture_first():  # read by the final write before its guarded UPDATE
        if not calls:  # the gesture's own clock reads come back here too
            calls.append(1)
            raw(client, "UPDATE chat_messages SET state = 'unknown', "
                "state_code = 'reply_timeout' WHERE id = :id", id=sent)
            assert run(client, turns.abandon, sent)
        return real()

    monkeypatch.setattr(turns, "now", gesture_first)
    assert run(client, turns.settle, sent, "admitted", AID, done) is None
    assert incoming(client) == [] and counts(client, chat) == before
    assert message(client, sent)["state"] == "abandoned"
    with session_of(client) as session:
        conn = session.connection().connection.driver_connection
        assert matches(conn, "zqlate") == []


def test_settle_stores_the_turn(client, monkeypatch):
    monkeypatch.setattr(turns, "now", lambda: FOLD)
    chat, sent = seeded_turn(client)
    token = secret()
    rows = (
        {"row_kind": "message", "row_id": 40, "role": "user", "text": "Réponds OK"},
        {"row_kind": "message", "row_id": 41, "role": "assistant", "text": "OK"},
        {"row_kind": "message", "row_id": 42, "role": "tool", "text": "outil"},
        {"row_kind": "message", "row_id": 43, "role": "assistant",
         "text": f"zqsuite clé {token}", "truncated": True},
    )
    done = conclude(Receipt("terminal", "completed", 1),
                    attribute([Page(rows, "c", False)], "Réponds OK"))
    assert run(client, turns.settle, sent, "admitted", AID, done) == "answered"
    out = message(client, sent)
    assert (out["state"], out["state_code"], out["hermes_row_id"]) == ("answered", None, 40)
    assert utc(out["settled_at"]) == FOLD.astimezone(UTC)
    replies = incoming(client)
    assert [m.hermes_row_id for m in replies] == [41, 43]
    assert [m.body for m in replies][0] == "OK"
    assert token not in replies[1].body and replies[1].redacted and replies[1].truncated
    for reply in replies:
        assert (reply.author, reply.in_reply_to, reply.state) == ("helios", sent, "received")
        # In UTC: an instant of the fold hour never equals one of another zone (PEP 495).
        assert reply.at.astimezone(UTC) == reply.created_at.astimezone(UTC) == FOLD.astimezone(UTC)
        assert reply.at.utcoffset() is not None
    assert counts(client, chat)[0] == 3
    assert utc(counts(client, chat)[1]) == FOLD.astimezone(UTC)
    with session_of(client) as session:
        conn = session.connection().connection.driver_connection
        assert matches(conn, "zqsuite") == [replies[1].id]
        assert matches(conn, f'"{token}"') == []


def test_settle_unknown_foreign_rows_keeps_the_turn_open(client):
    chat, sent = seeded_turn(client)
    before = counts(client, chat)
    done = conclude(Receipt("terminal", "completed", 1), attribute([], "Réponds OK"))
    assert run(client, turns.settle, sent, "admitted", AID, done) == "unknown"
    row = message(client, sent)
    assert (row["state"], row["state_code"], row["settled_at"], row["hermes_row_id"]) == (
        "unknown", "foreign_rows", None, None)
    # No new message: the thread keeps its count and its place in the list.
    assert incoming(client) == [] and counts(client, chat) == before


@pytest.mark.parametrize(("outcome", "state"), [("failed", "failed_after_submit"),
                                                ("interrupted", "cancelled")])
def test_a_turn_ended_without_reply_does_not_move_the_thread(client, outcome, state):
    chat, sent = seeded_turn(client)
    before = counts(client, chat)
    done = conclude(Receipt("terminal", outcome, 1), attribute(
        [Page(({"row_kind": "message", "row_id": 5, "role": "user", "text": "Réponds OK"},),
              "c", False)], "Réponds OK"))
    assert run(client, turns.settle, sent, "admitted", AID, done) == state
    assert incoming(client) == [] and counts(client, chat) == before


# --- Settling a readback: the code the message holds (cancelled only after reply_timeout) -------

READ_BACK = ["reply_timeout", "submit_lost", "restart_in_flight", "foreign_rows",
             "gateway_refused", "turn_lost"]
WITH_ADMISSION = ["reply_timeout", "foreign_rows", "turn_lost"]  # H4: an admission in hand


def cancelled() -> Conclusion:
    return Conclusion("cancelled", "turn_interrupted", 10, (Reply(11, "partiel", False, False),))


def test_a_stopped_turn_settles_from_reply_timeout(client):
    chat, sent = seeded_turn(client, "unknown", "reply_timeout")
    assert run(client, turns.settle, sent, "unknown", AID, cancelled(),
               current="reply_timeout") == "cancelled"
    row = message(client, sent)
    assert (row["state"], row["state_code"], row["hermes_row_id"]) == (
        "cancelled", "turn_interrupted", 10)
    assert [m.body for m in incoming(client)] == ["partiel"]


@pytest.mark.parametrize(
    "code", [c for c in READ_BACK if c not in ("reply_timeout", "foreign_rows")])
def test_a_cancelled_receipt_settles_from_reply_timeout_and_foreign_rows_only(client, code):
    # H4: `unknown → cancelled` is written from the two codes a readback may leave
    # (`reply_timeout`, `foreign_rows`); another code holds no admission or no running turn,
    # so it is refused here and nothing is written.
    chat, sent = seeded_turn(client, "unknown", code)
    before, count = message(client, sent), counts(client, chat)
    with pytest.raises(ValueError):
        run(client, turns.settle, sent, "unknown", AID, cancelled(), current=code)
    with pytest.raises(ValueError):
        run(client, turns.settle, sent, "unknown", AID, cancelled())
    assert message(client, sent) == before and incoming(client) == []
    assert counts(client, chat) == count


def test_a_cancelled_receipt_settles_from_foreign_rows(client):
    chat, sent = seeded_turn(client, "unknown", "foreign_rows")
    assert run(client, turns.settle, sent, "unknown", AID, cancelled(),
               current="foreign_rows") == "cancelled"
    assert message(client, sent)["state_code"] == "turn_interrupted"


@pytest.mark.parametrize("code", WITH_ADMISSION)
def test_a_readback_answers_from_a_code_with_an_admission(client, code):
    chat, sent = seeded_turn(client, "unknown", code)
    assert run(client, turns.settle, sent, "unknown", AID, answered(),
               current=code) == "answered"
    assert message(client, sent)["state"] == "answered" and len(incoming(client)) == 1


def test_a_settle_for_a_stale_code_writes_nothing(client):
    chat, sent = seeded_turn(client, "unknown", "submit_lost")
    before = message(client, sent)
    assert run(client, turns.settle, sent, "unknown", AID, answered(),
               current="reply_timeout") is None
    assert message(client, sent) == before and incoming(client) == []


@pytest.mark.parametrize("clash", ["reply", "user"])
def test_settle_duplicate_row_is_a_conflict(client, clash):
    chat, sent = seeded_turn(client)
    stored = seed_out(client, chat, "received", direction="in", body="déjà là",
                      hermes_row_id=11 if clash == "reply" else 10)
    before = counts(client, chat)
    done = Conclusion("answered", None, 10, (Reply(11, "OK", False, False),
                                             Reply(12, "suite", False, False)))
    assert run(client, turns.settle, sent, "admitted", AID, done) == "unknown"
    row = message(client, sent)
    assert (row["state"], row["state_code"], row["hermes_row_id"]) == (
        "unknown", "foreign_rows", None)
    assert [m.id for m in incoming(client)] == [stored]
    assert counts(client, chat) == before


# --- C10: Abandon against the final write --------------------------------------------------------


def test_abandon_committed_first_stores_nothing(client, monkeypatch):
    chat, sent = seeded_turn(client, "unknown")
    real = turns.now
    calls = []

    def abandon_between():  # the final write's clock, read before its guarded UPDATE
        if not calls:
            calls.append(1)
            assert run(client, turns.abandon, sent)
        return real()

    monkeypatch.setattr(turns, "now", abandon_between)
    assert run(client, turns.settle, sent, "unknown", AID, answered(),
               current="reply_timeout") is None
    assert message(client, sent)["state"] == "abandoned" and incoming(client) == []


def test_final_write_committed_first_refuses_abandon(client):
    chat, sent = seeded_turn(client, "unknown")
    assert run(client, turns.settle, sent, "unknown", AID, answered(),
               current="reply_timeout") == "answered"
    assert not run(client, turns.abandon, sent)
    assert message(client, sent)["state"] == "answered" and len(incoming(client)) == 1


def race(client, sent) -> dict:
    """Abandon and the final write of a readback, released together, each in its session."""
    barrier = threading.Barrier(2)
    out = {}
    writes = {"abandon": lambda s: turns.abandon(s, sent),
              "settle": lambda s: turns.settle(
                  s, sent, "unknown", AID, answered(), current="reply_timeout")}

    def go(name):
        barrier.wait()
        out[name] = run(client, writes[name])

    racers = [threading.Thread(target=go, args=(name,)) for name in writes]
    for racer in racers:
        racer.start()
    for racer in racers:
        racer.join()
    return out


def test_abandon_and_settle_race(client):
    for _ in range(5):
        _, sent = seeded_turn(client, "unknown")
        out = race(client, sent)
        state = message(client, sent)["state"]
        replies = [m for m in incoming(client) if m.in_reply_to == sent]
        if out["abandon"]:
            assert out["settle"] is None and state == "abandoned" and replies == []
        else:
            assert out["settle"] == "answered" and state == "answered" and len(replies) == 1
