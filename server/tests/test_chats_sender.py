"""The send of a queued chat message (plan lot 2 PR 3d-ii, G20 to G23; cases D1 to D6, D8 to
D10, D24 to D29 of the sender half), driven through `Sender.send` against the scripted Hermes
of `worker_support`. Time is a `VirtualClock`: nothing waits for a delay."""

import asyncio
from datetime import timedelta

import pytest
from chats_support import chat_settings, forbid_processes, raw, scalar, thread_id
from sender_support import VirtualClock, run_send, seed_queued
from worker_support import AID, BODY, SID, START, Sim, assistant_row, state, user_row

from nexus.chats import sender
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.link import Db


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def column(client, name: str, chat: str):
    return scalar(client, f"SELECT {name} FROM chat_threads WHERE id = :i", i=thread_id(chat))


def submits(rig) -> int:
    return rig.methods().count("prompt.submit")


# --- D1, D3: a new session, and what is committed before the frame ------------------------


def test_a_new_session_is_created_and_the_message_admitted(client, settings):
    sim = Sim()
    chat, mid = seed_queued(client)
    rig, link = run_send(client, settings, sim, mid, VirtualClock())
    assert link is not None and state(client, mid) == ("admitted", None)
    assert rig.open_at_return == 1  # the one connection, handed over open
    assert rig.methods() == ["runtime.describe", "session.create", "prompt.submit"]
    [params] = sim.submits
    assert params["text"] == BODY and params["submission_id"] == f"nexus-nx-chatmsg-{mid}"
    assert set(params) == {"session_id", "text", "submission_id"}
    stored = sim.created[f"nexus-nx-chat-{thread_id(chat)}"]
    assert column(client, "hermes_session_id", chat) == stored
    assert column(client, "hermes_profile", chat) == "default"
    assert column(client, "transcript_cursor", chat) is None
    assert scalar(client, "SELECT admission_id FROM chat_messages WHERE id = :i", i=mid) == AID


def test_submitting_is_committed_before_the_frame(client, settings):
    sim, seen = Sim(), []

    async def watch(_ws, _frame):
        seen.append(await asyncio.to_thread(state, client, mid))
        return False

    sim.hooks["prompt.submit"] = watch
    _chat, mid = seed_queued(client)
    run_send(client, settings, sim, mid, VirtualClock())
    assert seen == [("submitting", None)]


# --- D2, D27: an existing session, and the start cursor -----------------------------------


def test_the_cursor_is_read_to_an_empty_page_and_moved_before_the_frame(client, settings):
    sim, seen = Sim(), []
    sim.sessions[SID] = [user_row(1), assistant_row(2, "ok")]

    async def watch(_ws, _frame):
        seen.append(await asyncio.to_thread(lambda: scalar(
            client, "SELECT transcript_cursor FROM chat_threads WHERE id = :i",
            i=thread_id(chat))))
        return False

    sim.hooks["prompt.submit"] = watch
    chat, mid = seed_queued(client, sid=SID, profile="default")
    rig, _link = run_send(client, settings, sim, mid, VirtualClock())
    assert rig.methods() == ["runtime.describe", "session.resume", "session.transcript",
                             "session.transcript", "prompt.submit"]
    [resume] = [f for f in rig.gateway.frames if f.get("method") == "session.resume"]
    assert resume["params"] == {"session_id": SID, "omit_messages": True}
    assert seen == ["2"] and column(client, "transcript_cursor", chat) == "2"
    assert sim.creates == []


def test_not_found_with_no_kept_cursor_is_a_session_with_no_row(client, settings):
    sim = Sim()
    sim.refuse["session.transcript"] = "not_found"
    chat, mid = seed_queued(client, sid=SID, profile="default")
    run_send(client, settings, sim, mid, VirtualClock())
    assert state(client, mid) == ("admitted", None)
    assert column(client, "transcript_cursor", chat) is None


def test_another_refusal_of_the_start_read_is_retried(client, settings):
    sim, clock = Sim(), VirtualClock()
    sim.sessions[SID] = [user_row(1)]
    sim.refuse["session.transcript"] = "queue_full"
    chat, mid = seed_queued(client, sid=SID, profile="default")
    run_send(client, settings, sim, mid, clock)
    assert clock.sleeps == [10.0] and state(client, mid) == ("admitted", None)
    assert column(client, "transcript_cursor", chat) == "1"


def test_a_reset_during_the_start_read_does_not_stop_it(client, settings):
    sim, calls = Sim(), []
    sim.sessions[SID] = [user_row(1), assistant_row(2, "a"), assistant_row(3, "b")]

    async def reset_once(ws, frame):
        calls.append(1)
        if len(calls) > 1:
            return False
        await sim._send(ws, frame, result={"rows": [user_row(1)], "next_cursor": "1",
                                           "reset": True})
        return True

    sim.hooks["session.transcript"] = reset_once
    chat, mid = seed_queued(client, sid=SID, profile="default")
    run_send(client, settings, sim, mid, VirtualClock())
    assert column(client, "transcript_cursor", chat) == "3"  # the end counts, not the reset


def test_a_start_read_past_the_page_bound_is_retried_then_fails(client, settings, monkeypatch):
    monkeypatch.setattr(sender, "PAGES_MAX", 1)
    sim = Sim()
    sim.sessions[SID] = [user_row(1)]
    _chat, mid = seed_queued(client, sid=SID, profile="default")
    rig, _link = run_send(client, settings, sim, mid, VirtualClock())
    assert state(client, mid) == ("failed", "gateway_transcript") and submits(rig) == 0


def test_resume_refused_fails_at_once(client, settings):
    sim = Sim()
    sim.refuse["session.resume"] = "not_found"
    _chat, mid = seed_queued(client, sid=SID, profile="default")
    rig, _link = run_send(client, settings, sim, mid, VirtualClock())
    assert state(client, mid) == ("failed", "gateway_session_id")
    assert len(rig.attaches) == 1 and submits(rig) == 0  # permanent: one attempt


# --- D4, D5, D6: the bound ----------------------------------------------------------------


def test_attempts_at_0_10_and_30_seconds_then_failed_before_the_bound(client, settings):
    clock = VirtualClock()
    _chat, mid = seed_queued(client)
    errors = [GatewayError("gateway_inaccessible")] * 3
    rig, link = run_send(client, settings, Sim(), mid, clock, attach_errors=errors)
    assert link is None and state(client, mid) == ("failed", "gateway_inaccessible")
    assert clock.sleeps == [10.0, 20.0] and len(rig.attaches) == 3
    assert clock.now() - START == timedelta(seconds=30)  # failed at the third failure
    assert rig.gateway.connections == 0 and rig.gateway.frames == []


def test_a_gateway_back_after_the_failure_receives_nothing(client, settings):
    sim, clock = Sim(), VirtualClock()
    _chat, mid = seed_queued(client)
    rig, _link = run_send(client, settings, sim, mid, clock,
                          attach_errors=[GatewayError("gateway_down")] * 3)
    assert state(client, mid) == ("failed", "gateway_down")
    assert sim.submits == [] and rig.gateway.frames == []


def test_a_third_attempt_that_drags_past_the_bound_sends_nothing(client, settings):
    clock = VirtualClock()
    _chat, mid = seed_queued(client)
    errors = [GatewayError("gateway_inaccessible")] * 2 + [lambda: clock.advance(100)]
    rig, _link = run_send(client, settings, Sim(), mid, clock, attach_errors=errors)
    assert state(client, mid) == ("failed", "gateway_inaccessible")
    assert rig.methods() == [] and rig.gateway.connections == 0  # too late to connect


def test_no_attempt_is_planned_past_the_bound(client, settings):
    # Clicked 45 s ago: the second attempt (10 s) fits, the third (30 s) does not.
    clock = VirtualClock(START + timedelta(seconds=45))
    _chat, mid = seed_queued(client, created_at=START)
    errors = [GatewayError("gateway_down")] * 3
    rig, _link = run_send(client, settings, Sim(), mid, clock, attach_errors=errors)
    assert state(client, mid) == ("failed", "gateway_down")
    assert clock.sleeps == [10.0] and len(rig.attaches) == 2


@pytest.mark.parametrize("code", ["gateway_outdated", "gateway_not_local", "gateway_profile",
                                  "gateway_incompatible", "hermes_bin_missing"])
def test_permanent_codes_are_not_retried(client, settings, code):
    clock = VirtualClock()
    _chat, mid = seed_queued(client)
    rig, _link = run_send(client, settings, Sim(), mid, clock,
                          attach_errors=[GatewayError(code)] * 3)
    assert state(client, mid) == ("failed", code)
    assert len(rig.attaches) == 1 and clock.sleeps == []


def test_the_bound_is_read_again_under_the_lock_before_take(client, settings, monkeypatch):
    clock, sim = VirtualClock(), Sim()
    _chat, mid = seed_queued(client)
    original = Db._call

    def after_lock(self, work):
        def moved(session):
            if getattr(work, "__name__", "") == "_take":
                clock.advance(61)
            return work(session)
        moved.__name__ = getattr(work, "__name__", "work")
        return original(self, moved)

    monkeypatch.setattr(Db, "_call", after_lock)
    rig, link = run_send(client, settings, sim, mid, clock)
    assert link is None and sim.submits == [] and submits(rig) == 0
    assert state(client, mid) == ("failed", "gateway_timeout")


def test_a_message_late_before_its_first_attempt_fails_without_one(client, settings):
    clock = VirtualClock(START + timedelta(seconds=61))
    _chat, mid = seed_queued(client, created_at=START)
    rig, link = run_send(client, settings, Sim(), mid, clock)
    assert link is None and rig.attaches == []
    assert state(client, mid) == ("failed", "gateway_timeout")


def test_a_message_that_waited_behind_another_takes_the_last_code(client, settings):
    clock = VirtualClock(START + timedelta(seconds=61))

    async def met(_rig, sender_):
        sender_.last_code = "gateway_down"

    _chat, mid = seed_queued(client, created_at=START)
    run_send(client, settings, Sim(), mid, clock, scenario=met)
    assert state(client, mid) == ("failed", "gateway_down")


def test_expire_codes_and_its_own_look_at_the_bound(client, settings):
    _chat, young = seed_queued(client)
    _chat, old = seed_queued(client, created_at=START - timedelta(seconds=61))
    _chat, starved = seed_queued(client, created_at=START - timedelta(seconds=61))
    results = []

    async def scenario(rig, sender_):
        results.append(await sender_.expire(young))  # not late: nothing written
        results.append(await sender_.expire(old))
        results.append(await sender_.expire(starved, no_slot=True))
        results.append(await sender_.expire(old))  # already failed: nothing to do

    run_send(client, settings, Sim(), young, VirtualClock(), scenario=scenario)
    assert results == [False, True, True, False]
    assert state(client, old) == ("failed", "gateway_timeout")
    assert state(client, starved) == ("failed", "chat_capacity")


# --- D8, D9, D10: after the frame nothing is sent again ----------------------------------


def test_a_lost_answer_is_never_resent(client, settings):
    sim, clock = Sim(), VirtualClock()

    async def cut(ws, _frame):
        await ws.close()  # the frame arrived, no answer
        return True

    sim.hooks["prompt.submit"] = cut
    _chat, mid = seed_queued(client)
    rig, link = run_send(client, settings, sim, mid, clock)
    assert link is None and state(client, mid) == ("unknown", "submit_lost")
    assert submits(rig) == 1 and len(rig.attaches) == 1 and clock.sleeps == []


@pytest.mark.parametrize("reason", ["admission_conflict", "queue_full", "session_busy", None])
def test_every_refusal_is_uncertain(client, settings, reason):
    sim = Sim()
    sim.refuse["prompt.submit"] = reason
    _chat, mid = seed_queued(client)
    rig, link = run_send(client, settings, sim, mid, VirtualClock())
    assert link is None and state(client, mid) == ("unknown", "gateway_refused")
    assert submits(rig) == 1 and rig.open_at_return == 0


@pytest.mark.parametrize("result", [{"voice_stopped": True}, {}, {"status": "queued"},
                                    {"admission_id": "a b", "status": "queued"},
                                    {"admission_id": "x" * 129, "status": "queued"},
                                    {"admission_id": AID, "status": "weird"}])
def test_an_answer_without_admission_is_uncertain(client, settings, result):
    sim = Sim()
    sim.admission = result
    _chat, mid = seed_queued(client)
    rig, link = run_send(client, settings, sim, mid, VirtualClock())
    assert link is None and state(client, mid) == ("unknown", "submit_lost")
    assert submits(rig) == 1


# --- D24, D25, D28, D29: the session, the profile, the thread ------------------------------


def test_a_lost_create_is_retried_with_the_same_key(client, settings):
    sim, clock, lost = Sim(), VirtualClock(), []

    async def lose_once(ws, frame):
        if lost:
            return False
        lost.append(1)
        sim.created.setdefault(frame["params"]["request_id"], SID)  # Hermes did create it
        await ws.close()
        return True

    sim.hooks["session.create"] = lose_once
    chat, mid = seed_queued(client)
    rig, link = run_send(client, settings, sim, mid, clock)
    keys = {f["params"]["request_id"] for f in rig.gateway.frames
            if f.get("method") == "session.create"}
    assert keys == {f"nexus-nx-chat-{thread_id(chat)}"} and len(sim.created) == 1
    assert rig.methods().count("session.create") == 2 and clock.sleeps == [10.0]
    assert state(client, mid) == ("admitted", None) and link is not None


def test_a_refused_create_makes_the_thread_unusable(client, settings):
    sim = Sim()
    sim.refuse["session.create"] = "admission_conflict"
    _chat, mid = seed_queued(client)
    rig, _link = run_send(client, settings, sim, mid, VirtualClock())
    assert state(client, mid) == ("failed", "gateway_session_id")
    assert len(rig.attaches) == 1 and submits(rig) == 0


def test_the_session_of_another_thread_fails_the_take(client, settings):
    sim = Sim()
    chat, mid = seed_queued(client)
    other, _ = seed_queued(client)
    stored = sim.created.setdefault(f"nexus-nx-chat-{thread_id(chat)}", "20261208_101500_ffffff")
    raw(client, "UPDATE chat_threads SET hermes_session_id = :s WHERE id = :i",
        s=stored, i=thread_id(other))
    rig, _link = run_send(client, settings, sim, mid, VirtualClock())
    assert state(client, mid) == ("failed", "gateway_session_id") and submits(rig) == 0


def test_the_worker_rechecks_the_profile(client, settings):
    _chat, mid = seed_queued(client, sid=SID, profile="autre")
    rig, link = run_send(client, settings, Sim(), mid, VirtualClock())
    assert link is None and state(client, mid) == ("failed", "profile_changed")
    assert rig.attaches == [] and rig.gateway.frames == []


def test_a_deleted_thread_is_never_sent(client, settings):
    sim = Sim()

    async def delete(_ws, _frame):
        await asyncio.to_thread(raw, client, "DELETE FROM chat_threads WHERE id = :i",
                                i=thread_id(chat))
        return False

    sim.hooks["session.create"] = delete
    chat, mid = seed_queued(client)
    rig, link = run_send(client, settings, sim, mid, VirtualClock())
    assert link is None and sim.submits == [] and submits(rig) == 0
    assert scalar(client, "SELECT count(*) FROM chat_messages WHERE id = :i", i=mid) == 0


def test_a_message_no_longer_queued_is_left_alone(client, settings):
    _chat, mid = seed_queued(client)
    raw(client, "UPDATE chat_messages SET state = 'failed', state_code = 'gateway_down' "
                "WHERE id = :i", i=mid)
    rig, link = run_send(client, settings, Sim(), mid, VirtualClock())
    assert link is None and rig.attaches == []
