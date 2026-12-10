"""The writes of the gestures on an `unknown` message (plan lot 2 PR 4b, H4, H7; cases K3, K9):
`resume_wait`, `recode` and the final write of a readback when a row of the turn is already
stored. Each is guarded by the state, the code read and the admission read."""

import pytest
from chats_support import chat_settings, forbid_processes, raw, seed_out
from test_chats_turns import (
    AID,
    answered,
    cancelled,
    counts,
    incoming,
    message,
    run,
    seeded_turn,
)

from nexus.chats import turns


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


READ = ["reply_timeout", "foreign_rows"]
NO_ADMISSION = ["submit_lost", "gateway_refused", "restart_in_flight"]


def clash(client, chat, row_id: int = 11) -> None:
    """A row of the thread that already holds the Hermes row id of the reply."""
    seed_out(client, chat, "received", direction="in", hermes_row_id=row_id)


# --- resume_wait: unknown → admitted ----------------------------------------------------------


@pytest.mark.parametrize("code", READ)
def test_resume_wait_goes_back_to_admitted_and_keeps_admitted_at(client, code):
    chat, sent = seeded_turn(client, "unknown", code)
    before = message(client, sent)
    assert run(client, turns.resume_wait, sent, AID, code) is True
    row = message(client, sent)
    assert (row["state"], row["state_code"], row["admission_id"]) == ("admitted", None, AID)
    assert row["admitted_at"] == before["admitted_at"] and row["settled_at"] is None


@pytest.mark.parametrize("code", NO_ADMISSION + ["turn_lost"])
def test_resume_wait_refuses_a_code_that_cannot_resume(client, code):
    chat, sent = seeded_turn(client, "unknown", code)
    before = message(client, sent)
    with pytest.raises(ValueError):
        run(client, turns.resume_wait, sent, AID, code)
    assert message(client, sent) == before


def test_resume_wait_writes_nothing_for_another_code_admission_or_state(client):
    chat, sent = seeded_turn(client, "unknown", "reply_timeout")
    before = message(client, sent)
    assert run(client, turns.resume_wait, sent, AID, "foreign_rows") is False  # stale code
    assert run(client, turns.resume_wait, sent, "adm-other", "reply_timeout") is False
    assert message(client, sent) == before
    raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=sent)
    assert run(client, turns.resume_wait, sent, AID, "reply_timeout") is False
    assert message(client, sent)["state"] == "abandoned"


# --- recode: unknown → unknown ----------------------------------------------------------------


@pytest.mark.parametrize(("code", "new"), [
    ("reply_timeout", "turn_lost"), ("foreign_rows", "turn_lost"),
    ("reply_timeout", "foreign_rows"),
])
def test_recode_changes_the_code_only(client, code, new):
    chat, sent = seeded_turn(client, "unknown", code)
    before = message(client, sent)
    assert run(client, turns.recode, sent, AID, code, new) is True
    row = message(client, sent)
    assert (row["state"], row["state_code"]) == ("unknown", new)
    assert {k: v for k, v in row.items() if k != "state_code"} == {
        k: v for k, v in before.items() if k != "state_code"}


def test_recode_refuses_what_the_table_refuses(client):
    chat, sent = seeded_turn(client, "unknown", "turn_lost")
    with pytest.raises(ValueError):
        run(client, turns.recode, sent, AID, "turn_lost", "foreign_rows")
    chat, sent = seeded_turn(client, "unknown", "reply_timeout")
    with pytest.raises(ValueError):
        run(client, turns.recode, sent, AID, "reply_timeout", "reply_timeout")
    with pytest.raises(ValueError):
        run(client, turns.recode, sent, AID, "reply_timeout", "submit_lost")


def test_recode_writes_nothing_for_a_stale_code_admission_or_state(client):
    chat, sent = seeded_turn(client, "unknown", "reply_timeout")
    before = message(client, sent)
    assert run(client, turns.recode, sent, AID, "foreign_rows", "turn_lost") is False
    assert run(client, turns.recode, sent, "adm-other", "reply_timeout", "turn_lost") is False
    assert message(client, sent) == before
    raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=sent)
    assert run(client, turns.recode, sent, AID, "reply_timeout", "turn_lost") is False


# --- settle on `unknown` when a row of the turn is already stored (K9) -------------------------


@pytest.mark.parametrize("code", READ)
def test_a_stored_row_rolls_back_then_recodes_foreign_rows(client, code):
    chat, sent = seeded_turn(client, "unknown", code)
    clash(client, chat)
    before, count = message(client, sent), counts(client, chat)
    assert run(client, turns.settle, sent, "unknown", AID, answered(), current=code) == "unknown"
    row = message(client, sent)
    assert (row["state"], row["state_code"], row["hermes_row_id"]) == (
        "unknown", "foreign_rows", before["hermes_row_id"])
    assert len(incoming(client)) == 1 and counts(client, chat) == count  # only the seeded one


def test_a_stored_row_with_a_cancelled_turn_recodes_too(client):
    chat, sent = seeded_turn(client, "unknown", "reply_timeout")
    clash(client, chat)
    assert run(client, turns.settle, sent, "unknown", AID, cancelled(),
               current="reply_timeout") == "unknown"
    assert message(client, sent)["state_code"] == "foreign_rows"


def test_a_stored_row_from_turn_lost_goes_to_lost_and_stores_nothing(client):
    chat, sent = seeded_turn(client, "unknown", "turn_lost")
    clash(client, chat)
    count = counts(client, chat)
    assert run(client, turns.settle, sent, "unknown", AID, answered(),
               current="turn_lost") == "lost"
    row = message(client, sent)
    assert (row["state"], row["state_code"], row["settled_at"] is not None) == (
        "lost", None, True)
    assert len(incoming(client)) == 1 and counts(client, chat) == count


def test_a_concurrent_change_wins_over_the_recoding(client, monkeypatch):
    # The row already stored makes the first write fail; before the recoding, the message is
    # abandoned: the recoding writes nothing and says so.
    chat, sent = seeded_turn(client, "unknown", "reply_timeout")
    clash(client, chat)
    real = turns.recode

    def late(session, message_id, admission_id, current, code):
        raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=message_id)
        return real(session, message_id, admission_id, current, code)

    monkeypatch.setattr(turns, "recode", late)
    assert run(client, turns.settle, sent, "unknown", AID, answered(),
               current="reply_timeout") is None
    assert message(client, sent)["state"] == "abandoned"


@pytest.mark.parametrize("code", NO_ADMISSION)
def test_settle_on_unknown_refuses_a_code_without_an_admission_before_any_write(client, code):
    chat, sent = seeded_turn(client, "unknown", code)
    clash(client, chat)
    before = message(client, sent)
    with pytest.raises(ValueError):
        run(client, turns.settle, sent, "unknown", AID, answered(), current=code)
    with pytest.raises(ValueError):
        run(client, turns.settle, sent, "unknown", AID, answered())
    assert message(client, sent) == before
