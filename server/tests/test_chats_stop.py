"""Arrêter a message (plan lot 2 PR 4c, H12; cases P1 to P6): `session.interrupt` for the
generation of our admission only, never a write of `cancelled` by the gesture itself on an
`admitted` message (the wait of the worker does it), the follow of an `unknown` `reply_timeout`
turn, and no answer of failure after the frame with effect."""

import asyncio
import json

import pytest
from chat_worker_support import until
from chats_support import forbid_processes, scalar
from readback_support import attempt, drive, gesture, settings_of
from sender_support import VirtualClock
from worker_support import START, Sim, inbound, seed_wait, state

from nexus.chats import gesture_runner as runner
from nexus.chats import gestures
from nexus.chats.gesture_runner import Outcome

STARTED = {"status": "started", "execution_generation": 7}
INTERRUPTED = [{"status": "terminal", "outcome": "interrupted"}]
APPROVAL = "hermes-approval-41"


@pytest.fixture
def settings(tmp_path):
    return settings_of(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)
    monkeypatch.setattr("nexus.chats.waiter.RECEIPT_SECONDS", 0.05)


def seeded(client, sim, name="admitted", code=None, **kwargs):
    return seed_wait(client, sim, state=name, code=code, at=START, **kwargs)[1]


def stop(client, settings, sim, mid, **options):
    return gesture(client, settings, sim, mid, "stop", **options)


def refusal(out) -> tuple[int, str]:
    return out.status, out.code


# --- P1: the interruption is for our generation, the wait of the worker settles ------------------


def test_stop_interrupts_our_generation_and_the_wait_settles(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = INTERRUPTED
    mid = seeded(client, sim, replies=("début de réponse",))
    box = {}

    async def scenario(h):
        await h.worker.tick()  # the wait of the message, attached
        assert h.worker.waiting == {mid}
        box["out"] = await attempt(h.worker, mid, "stop")
        box["right_after"] = sim.interrupts[:]
        await until(lambda: state(client, mid)[0] == "cancelled", "the wait wrote the end")
        await h.worker.join()

    harness = drive(client, settings, sim, scenario)
    assert box["out"] == Outcome("admitted", None, 202, asked=True)  # the gesture wrote nothing
    assert len(box["right_after"]) == 1 and set(box["right_after"][0]) == {
        "session_id", "execution_generation"} and box["right_after"][0]["execution_generation"] == 7
    assert box["right_after"][0]["session_id"] in sim.lives  # the live id given at a resume
    assert state(client, mid) == ("cancelled", "turn_interrupted")
    assert inbound(client) == 1  # the partial reply is kept, by the wait
    assert "prompt.submit" not in harness.methods() and len(sim.interrupts) == 1


def test_stop_never_writes_the_end_itself(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = INTERRUPTED  # no wait runs in this worker: nobody settles
    mid = seeded(client, sim)
    harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("admitted", None, 202, asked=True)
    assert state(client, mid) == ("admitted", None) and len(sim.interrupts) == 1
    methods = harness.methods()
    assert methods[:3] == ["runtime.describe", "session.resume", "prompt.receipt"]
    assert methods[3] == "session.interrupt" and methods[-1] == "session.detach"


# --- P2: a turn that has not started is not ours to interrupt ------------------------------------


@pytest.mark.parametrize(("name", "code"), [("admitted", None), ("unknown", "reply_timeout")])
def test_a_turn_not_started_is_a_409_and_nothing_is_interrupted(client, settings, name, code):
    sim = Sim()
    sim.receipts = [{"status": "queued", "execution_generation": 7}]
    mid = seeded(client, sim, name, code)
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (409, "turn_not_started")
    assert sim.interrupts == [] and "session.interrupt" not in harness.methods()
    assert state(client, mid) == (name, code)
    assert harness.open_connections() == 0


@pytest.mark.parametrize("generation", [None, True, "7"])
def test_a_started_turn_without_a_generation_is_not_interrupted(client, settings, generation):
    sim = Sim()
    sim.receipts = [{"status": "started", "execution_generation": generation}]
    mid = seeded(client, sim)
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_protocol")
    assert sim.interrupts == [] and state(client, mid) == ("admitted", None)
    assert harness.open_connections() == 0


# --- P3: the race with an answer ------------------------------------------------------------------


def test_a_stale_generation_means_the_turn_already_settled(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    mid = seeded(client, sim)

    async def hook(_ws, _frame):  # Hermes settles `completed`, then refuses the interruption
        sim.receipts = [{"status": "terminal", "outcome": "completed"}]
        sim.refuse["session.interrupt"] = "stale_generation"
        return False

    sim.hooks["session.interrupt"] = hook
    box = {}

    async def scenario(h):
        await h.worker.tick()
        box["out"] = await attempt(h.worker, mid, "stop")
        await until(lambda: state(client, mid)[0] == "answered", "the wait stores the answer")
        await h.worker.join()

    drive(client, settings, sim, scenario)
    assert box["out"].status == 202 and not isinstance(box["out"], runner.GestureError)
    assert state(client, mid) == ("answered", None) and inbound(client) == 1


def test_another_refusal_is_a_503_and_nothing_is_written(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.refuse["session.interrupt"] = "internal_error"
    mid = seeded(client, sim)
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_refused")
    assert "internal_error" not in out.message and state(client, mid) == ("admitted", None)
    assert harness.open_connections() == 0


# --- P4: an `unknown` `reply_timeout` turn: interrupted, then followed ---------------------------


def test_an_interrupted_unknown_turn_is_cancelled(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = INTERRUPTED
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("cancelled", "turn_interrupted", wrote=True)
    assert state(client, mid) == ("cancelled", "turn_interrupted") and inbound(client) == 1
    assert len(sim.interrupts) == 1 and "prompt.submit" not in harness.methods()


def test_a_turn_already_terminal_is_settled_without_an_interruption(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": "completed"}]
    mid = seeded(client, sim, "unknown", "reply_timeout")
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("answered", None, wrote=True) and sim.interrupts == []
    assert state(client, mid) == ("answered", None) and inbound(client) == 1


def test_an_ambiguous_end_recodes_foreign_rows(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = [{"status": "terminal", "outcome": "completed"}]
    mid = seeded(client, sim, "unknown", "reply_timeout", replies=())
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "foreign_rows", wrote=True) and inbound(client) == 0
    assert state(client, mid) == ("unknown", "foreign_rows")


@pytest.mark.parametrize("receipts", [[{"status": "unknown"}],
                                      [STARTED, {"status": "unknown"}]])
def test_a_lost_turn_is_recoded_turn_lost(client, settings, receipts):
    sim = Sim()
    sim.receipts = receipts
    sim.after_interrupt = [{"status": "unknown"}]
    mid = seeded(client, sim, "unknown", "reply_timeout")
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "turn_lost", wrote=True)
    assert state(client, mid) == ("unknown", "turn_lost")
    assert len(sim.interrupts) == (1 if receipts[0]["status"] == "started" else 0)


def test_a_turn_that_keeps_going_is_followed_for_ten_seconds_then_a_202(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]  # never ends
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "reply_timeout", 202, asked=True)
    assert state(client, mid) == ("unknown", "reply_timeout")
    polls = round(gestures.FOLLOW_SECONDS / gestures.FOLLOW_EVERY)
    assert harness.clock.sleeps == [gestures.FOLLOW_EVERY] * polls
    assert gestures.FOLLOW_SECONDS == 10.0
    assert sim.polls == 1 + polls and len(sim.interrupts) == 1


def test_the_follow_is_ten_seconds_in_all_the_calls_included(client, settings):
    sim, clock = Sim(), VirtualClock(START)
    sim.receipts = [STARTED]

    async def slow(_ws, _frame):  # each receipt of the follow takes three seconds
        if sim.interrupts:
            clock.advance(3)
        return False

    sim.hooks["prompt.receipt"] = slow
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness, out = stop(client, settings, sim, mid, clock=clock)
    assert out == Outcome("unknown", "reply_timeout", 202, asked=True)
    assert harness.clock.sleeps == [gestures.FOLLOW_EVERY] * 2  # not five: 2+3+2+3 = 10 s
    assert sim.polls == 1 + 2


def test_a_receipt_that_never_answers_ends_the_follow_at_its_deadline(
        client, settings, monkeypatch):
    monkeypatch.setattr(gestures, "FOLLOW_SECONDS", 0.2)
    sim, stuck = Sim(), asyncio.Event()
    sim.receipts = [STARTED]

    async def silent(_ws, _frame):
        if sim.interrupts:
            await stuck.wait()
        return False

    sim.hooks["prompt.receipt"] = silent

    async def scenario(h):
        try:
            box["out"] = await attempt(h.worker, mid, "stop")
        finally:
            stuck.set()

    box = {}
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness = drive(client, settings, sim, scenario)
    assert box["out"] == Outcome("unknown", "reply_timeout", 202, asked=True)
    # the pause itself is bounded by what is left of the follow
    assert harness.clock.sleeps == pytest.approx([0.2])


def test_the_stop_asked_survives_a_follow_cut_short(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]

    async def cut(ws, _frame):  # the interruption was answered, then the follow loses the link
        if sim.interrupts:
            await ws.close()
            return True
        return False

    sim.hooks["prompt.receipt"] = cut
    mid = seeded(client, sim, "unknown", "reply_timeout")
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "reply_timeout", 202, asked=True)


def test_the_end_arrives_during_the_follow(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = [STARTED, STARTED, {"status": "terminal", "outcome": "interrupted"}]
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("cancelled", "turn_interrupted", wrote=True)
    assert harness.clock.sleeps == [gestures.FOLLOW_EVERY] * 3


# --- P5: the states ---------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "code"), [
    ("queued", None), ("submitting", None), ("failed", "gateway_down"), ("answered", None),
    ("failed_after_submit", "turn_failed"), ("lost", None), ("abandoned", None),
    ("unknown", "submit_lost"), ("unknown", "gateway_refused"), ("unknown", "restart_in_flight"),
    ("unknown", "foreign_rows"), ("unknown", "turn_lost"), ("unknown", None),
])
def test_any_other_state_is_a_409_wrong_state_without_a_connection(
        client, settings, name, code):
    sim = Sim()
    mid = seeded(client, sim, name, code)
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (409, "wrong_state") and harness.rig.attaches == []
    assert state(client, mid) == (name, code) and sim.interrupts == []


def test_a_cancelled_message_is_answered_as_it_is(client, settings):
    sim = Sim()
    mid = seeded(client, sim, "cancelled", "turn_interrupted")
    harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("cancelled", "turn_interrupted") and harness.rig.attaches == []


def test_a_missing_message_is_a_404_without_a_connection(client, settings):
    sim = Sim()
    harness, out = stop(client, settings, sim, 987654)
    assert refusal(out) == (404, "not_found") and harness.rig.attaches == []


def test_a_thread_without_a_session_is_a_503_before_any_connection(client, settings):
    sim = Sim()
    mid = seeded(client, sim)
    from chats_support import raw
    raw(client, "UPDATE chat_threads SET hermes_session_id = NULL")
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_session_id") and harness.rig.attaches == []


# --- P6: a suspended turn (case 8 bis) ---------------------------------------------------------


def test_a_suspended_turn_is_interrupted_never_answered(client, settings):
    sim = Sim()  # the turn waits for an approval: only an interruption frees it
    sim.receipts = [STARTED]
    sim.after_interrupt = INTERRUPTED

    async def ask_approval(ws, _frame):  # Hermes asks the client, with a known id
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": APPROVAL, "method": "approval.request",
                                  "params": {"session_id": "any", "tool": "shell"}}))
        return False

    sim.hooks["prompt.receipt"] = ask_approval
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness, out = stop(client, settings, sim, mid)
    assert out.state == "cancelled" and len(sim.interrupts) == 1
    allowed = {"runtime.describe", "session.resume", "prompt.receipt", "session.interrupt",
               "session.transcript", "session.detach"}
    assert set(harness.methods()) == allowed
    # The raw frames: `methods()` ignores the `result` frames, which are the ones that matter.
    frames = [f for f in harness.rig.gateway.frames if f.get("id") == APPROVAL]
    assert frames and all("result" not in f for f in frames)  # never an answer of the approval
    assert all(f.get("error", {}).get("code") == -32601 for f in frames)  # refused, nothing more


# --- the bound and the stop of the worker: never a failure after the frame with effect ----------


def test_a_cut_after_the_interruption_is_a_202_with_the_known_state(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    mid = seeded(client, sim, "unknown", "reply_timeout")

    async def hook(ws, _frame):  # the interruption is received, the connection drops
        await ws.close()
        return True

    sim.hooks["session.interrupt"] = hook
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "reply_timeout", 202)
    assert state(client, mid) == ("unknown", "reply_timeout")


def test_the_bound_before_the_interruption_is_a_503_and_sends_nothing(
        client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.2)
    sim, stuck = Sim(), asyncio.Event()
    sim.receipts = [STARTED]

    async def silent(_ws, _frame):
        await stuck.wait()
        return True

    sim.hooks["prompt.receipt"] = silent
    mid = seeded(client, sim)
    box = {}

    async def scenario(h):
        try:
            box["out"] = await attempt(h.worker, mid, "stop")
        finally:
            stuck.set()

    harness = drive(client, settings, sim, scenario)
    assert refusal(box["out"]) == (503, "gateway_timeout") and sim.interrupts == []
    assert harness.open_connections() == 0


def test_a_bound_used_up_before_the_interruption_sends_no_frame(client, settings, monkeypatch):
    monkeypatch.setattr(runner.Run, "within", lambda self: False)
    sim = Sim()
    sim.receipts = [STARTED]
    mid = seeded(client, sim)
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_timeout") and sim.interrupts == []
    assert state(client, mid) == ("admitted", None) and harness.open_connections() == 0


def test_a_bound_used_up_during_the_follow_is_a_202_and_reads_no_more(
        client, settings, monkeypatch):
    calls = []
    monkeypatch.setattr(runner.Run, "within", lambda self: not calls.append(1) and len(calls) < 2)
    sim = Sim()
    sim.receipts = [STARTED]
    mid = seeded(client, sim, "unknown", "reply_timeout")
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "reply_timeout", 202, asked=True)
    assert len(sim.interrupts) == 1 and sim.polls == 1  # the receipt of the sleep never left


def test_the_wait_expiring_during_a_stop_leaves_the_message_unknown_then_readable(
        client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    mid = seeded(client, sim)
    box = {}

    async def hook(_ws, _frame):  # the deadline of the wait passes while the interruption leaves
        box["clock"].advance(120)
        return False

    sim.hooks["session.interrupt"] = hook

    async def scenario(h):
        box["clock"] = h.clock
        await h.worker.tick()
        box["out"] = await attempt(h.worker, mid, "stop")
        await until(lambda: state(client, mid)[0] == "unknown", "the wait expired")
        await h.worker.join()
        sim.receipts = INTERRUPTED  # Hermes did interrupt: Relire settles it
        box["again"] = await attempt(h.worker, mid, "readback")

    drive(client, settings, sim, scenario)
    assert box["out"] == Outcome("admitted", None, 202, asked=True)
    assert box["again"] == Outcome("cancelled", "turn_interrupted", wrote=True)
    assert state(client, mid) == ("cancelled", "turn_interrupted")


def allow(monkeypatch, count: int) -> None:
    """`Run.within` is true for its first `count` calls, then the bound is used up."""
    calls = []
    monkeypatch.setattr(runner.Run, "within", lambda self: not calls.append(1) and (
        len(calls) <= count))


def test_a_bound_used_up_while_reading_the_rows_writes_nothing_and_is_a_503(
        client, settings, monkeypatch):
    allow(monkeypatch, 1)  # the first page is read, the bound ends before the next one
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": "completed"}]
    mid = seeded(client, sim, "unknown", "reply_timeout")
    harness, out = stop(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_timeout") and sim.interrupts == []
    assert state(client, mid) == ("unknown", "reply_timeout") and inbound(client) == 0
    assert harness.open_connections() == 0


def test_a_bound_used_up_while_reading_the_rows_after_the_frame_is_a_202(
        client, settings, monkeypatch):
    allow(monkeypatch, 3)  # the interruption, the follow, the first page; then no more
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = INTERRUPTED
    mid = seeded(client, sim, "unknown", "reply_timeout")
    _harness, out = stop(client, settings, sim, mid)
    assert out == Outcome("unknown", "reply_timeout", 202, asked=True)
    assert len(sim.interrupts) == 1
    assert state(client, mid) == ("unknown", "reply_timeout") and inbound(client) == 0


def test_the_worker_stopping_after_the_interruption_is_a_202(client, settings):
    sim, stuck = Sim(), asyncio.Event()
    sim.receipts = [STARTED]
    mid = seeded(client, sim, "unknown", "reply_timeout")
    box = {}

    async def hook(_ws, _frame):
        box["frame"] = True
        await stuck.wait()  # the answer of the interruption never comes
        return True

    sim.hooks["session.interrupt"] = hook

    async def scenario(h):
        try:
            task = asyncio.create_task(h.worker.gesture(mid, "stop"))
            await until(lambda: box.get("frame"), "the interruption left")
            await h.worker.stop()
            box["out"] = await task
        finally:
            stuck.set()

    harness = drive(client, settings, sim, scenario)
    assert box["out"] == Outcome("unknown", "reply_timeout", 202)
    assert state(client, mid) == ("unknown", "reply_timeout")
    assert harness.open_connections() == 0
    assert "session.detach" not in harness.methods()  # closed, not detached


def test_stop_on_the_message_is_never_a_second_frame_for_a_second_click(client, settings):
    sim = Sim()
    sim.receipts = [STARTED]
    mid = seeded(client, sim)

    async def scenario(h):
        gate = asyncio.Event()

        async def hold(_ws, _frame):
            await gate.wait()
            return False

        sim.hooks["session.interrupt"] = hold
        first = asyncio.create_task(h.worker.gesture(mid, "stop"))
        try:
            await until(lambda: h.methods().count("prompt.receipt") == 1, "first in flight")
            second = await attempt(h.worker, mid, "stop")
            assert refusal(second) == (409, "gesture_pending")
        finally:
            gate.set()  # also when the assertion fails: the first gesture ends, no hang
        assert (await first).status == 202

    drive(client, settings, sim, scenario)
    assert len(sim.interrupts) == 1
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 1
