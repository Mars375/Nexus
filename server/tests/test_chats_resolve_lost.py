"""Clore the lost turn (plan lot 2 PR 4c, H13; cases L1 to L5): `prompt.resolve_unknown` with the
generation read just before, a turn Hermes already settled needs no frame, only `answered` or
`lost` is ever written (nothing else is in the table from `turn_lost`), a reply that was
produced is never hidden, and no answer of failure after the frame with effect."""

import asyncio

import pytest
from chat_worker_support import until
from chats_support import forbid_processes, new_thread, raw, scalar, seed_out
from readback_support import attempt, drive, gesture, settings_of
from worker_support import AID, START, Sim, inbound, seed_wait, state

from nexus.chats import gesture_runner as runner
from nexus.chats.gesture_runner import Outcome

LOST = {"status": "unknown", "execution_generation": 3}


@pytest.fixture
def settings(tmp_path):
    return settings_of(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def seeded(client, sim, name="unknown", code="turn_lost", **kwargs):
    return seed_wait(client, sim, state=name, code=code, at=START, **kwargs)[1]


def close(client, settings, sim, mid, **options):
    return gesture(client, settings, sim, mid, "resolve_lost", **options)


def refusal(out) -> tuple[int, str]:
    return out.status, out.code


# --- L1: the generation read just before is the one sent --------------------------------------


def test_the_generation_read_just_before_is_sent_and_the_turn_is_lost(client, settings):
    sim = Sim()
    sim.receipts = [LOST]
    sim.resolution = {"status": "terminal", "outcome": "cancelled"}
    mid = seeded(client, sim)
    harness, out = close(client, settings, sim, mid)
    assert out == Outcome("lost", None, wrote=True)
    assert len(sim.lives) == 1  # one connection: the live id Hermes gave at the resume
    assert sim.resolves == [{"session_id": next(iter(sim.lives)), "admission_id": AID,
                             "execution_generation": 3}]
    assert state(client, mid) == ("lost", None) and inbound(client) == 0
    assert scalar(client, "SELECT settled_at FROM chat_messages WHERE id = :i", i=mid)
    methods = harness.methods()
    assert methods[:3] == ["runtime.describe", "session.resume", "prompt.receipt"]
    assert "prompt.resolve_unknown" in methods and methods[-1] == "session.detach"
    assert "prompt.submit" not in methods and harness.open_connections() == 0


# --- L2: Hermes already settled it ---------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["failed", "interrupted", "cancelled", "surprise"])
def test_a_turn_already_terminal_is_closed_without_a_frame(client, settings, outcome):
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": outcome}]
    mid = seeded(client, sim)
    harness, out = close(client, settings, sim, mid)
    assert out == Outcome("lost", None, wrote=True) and sim.resolves == []
    assert state(client, mid) == ("lost", None) and inbound(client) == 0
    assert "session.transcript" not in harness.methods()  # no reply to keep: nothing to read


def test_a_completed_turn_already_terminal_keeps_its_answer(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": "completed"}]
    mid = seeded(client, sim, replies=("réponse produite",))
    _harness, out = close(client, settings, sim, mid)
    assert out == Outcome("answered", None, wrote=True) and sim.resolves == []
    assert state(client, mid) == ("answered", None) and inbound(client) == 1


# --- L3: what the resolution says -----------------------------------------------------------------


def test_a_completed_resolution_with_its_reply_is_answered(client, settings):
    sim = Sim()
    sim.receipts = [LOST]
    mid = seeded(client, sim, replies=("réponse produite",))  # default resolution: completed
    _harness, out = close(client, settings, sim, mid)
    assert out == Outcome("answered", None, wrote=True) and len(sim.resolves) == 1
    assert state(client, mid) == ("answered", None) and inbound(client) == 1


@pytest.mark.parametrize("resolution", [
    {"status": "terminal", "outcome": "failed"},
    {"status": "terminal", "outcome": "interrupted"},
    {"status": "terminal", "outcome": "unheard_of"},
    {"status": "terminal"},
])
def test_any_other_resolution_is_lost_and_stores_nothing(client, settings, resolution):
    sim = Sim()
    sim.receipts = [LOST]
    sim.resolution = resolution
    mid = seeded(client, sim)
    harness, out = close(client, settings, sim, mid)
    assert out == Outcome("lost", None, wrote=True)
    assert state(client, mid) == ("lost", None) and inbound(client) == 0
    assert "session.transcript" not in harness.methods()


def test_a_completed_resolution_without_a_reply_is_lost(client, settings):
    sim = Sim()
    sim.receipts = [LOST]
    mid = seeded(client, sim, replies=())  # cannot be attributed: never a guessed answer
    _harness, out = close(client, settings, sim, mid)
    assert out == Outcome("lost", None, wrote=True)
    assert state(client, mid) == ("lost", None) and inbound(client) == 0


@pytest.mark.parametrize("terminal_first", [False, True])
def test_a_row_already_stored_closes_the_turn_without_a_second_entrant(
        client, settings, terminal_first):
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": "completed"}] if terminal_first else [LOST]
    chat, mid = seed_wait(client, sim, state="unknown", code="turn_lost", at=START)
    seed_out(client, chat, "received", direction="in", hermes_row_id=2)  # the reply's row
    before = scalar(client, "SELECT count(*) FROM chat_messages")
    _harness, out = close(client, settings, sim, mid)
    assert out == Outcome("lost", None, wrote=True)  # never `unknown → unknown`, never a 500
    assert state(client, mid) == ("lost", None)
    assert scalar(client, "SELECT count(*) FROM chat_messages") == before


def test_a_resolution_that_is_not_terminal_is_a_202_and_nothing_is_written(client, settings):
    sim = Sim()
    sim.receipts = [LOST]
    sim.resolution = {"status": "started"}
    mid = seeded(client, sim)
    harness, out = close(client, settings, sim, mid)
    assert out == Outcome("unknown", "turn_lost", 202)
    assert state(client, mid) == ("unknown", "turn_lost") and harness.open_connections() == 0
    # Clore again reads a receipt that is now terminal and writes without a second frame.
    sim.receipts = [{"status": "terminal", "outcome": "cancelled"}]
    again = drive(client, settings, sim, lambda h: _again(h, mid))
    assert state(client, mid) == ("lost", None) and len(sim.resolves) == 1
    assert again is not None


async def _again(h, mid):
    assert (await attempt(h.worker, mid, "resolve_lost")).state == "lost"


def test_a_bound_used_up_before_the_frame_sends_none(client, settings, monkeypatch):
    monkeypatch.setattr(runner.Run, "within", lambda self: False)
    sim = Sim()
    sim.receipts = [LOST]
    mid = seeded(client, sim)
    harness, out = close(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_timeout") and sim.resolves == []
    assert state(client, mid) == ("unknown", "turn_lost") and harness.open_connections() == 0


def allow(monkeypatch, count: int) -> None:
    """`Run.within` is true for its first `count` calls, then the bound is used up."""
    calls = []
    monkeypatch.setattr(runner.Run, "within", lambda self: not calls.append(1) and (
        len(calls) <= count))


@pytest.mark.parametrize(("receipt", "count", "expected"), [
    (LOST, 2, Outcome("unknown", "turn_lost", 202)),  # the frame left: the known state
    ({"status": "terminal", "outcome": "completed"}, 1, None),  # no frame: a 503
])
def test_a_bound_used_up_while_reading_the_rows_never_hides_a_reply(
        client, settings, monkeypatch, receipt, count, expected):
    allow(monkeypatch, count)  # the first page is read, the bound ends before the next one
    sim = Sim()
    sim.receipts = [receipt]
    mid = seeded(client, sim, replies=("réponse produite",))
    harness, out = close(client, settings, sim, mid)
    if expected is None:
        assert refusal(out) == (503, "gateway_timeout")
    else:
        assert out == expected
    assert state(client, mid) == ("unknown", "turn_lost") and inbound(client) == 0
    assert harness.open_connections() == 0


def test_a_cut_after_the_frame_is_a_202_with_the_known_state(client, settings):
    sim = Sim()
    sim.receipts = [LOST]
    mid = seeded(client, sim)

    async def hook(ws, _frame):  # received, then the connection drops before the answer
        await ws.close()
        return True

    sim.hooks["prompt.resolve_unknown"] = hook
    _harness, out = close(client, settings, sim, mid)
    assert out == Outcome("unknown", "turn_lost", 202)
    assert state(client, mid) == ("unknown", "turn_lost")


def test_the_worker_stopping_after_the_frame_is_a_202(client, settings):
    sim, stuck = Sim(), asyncio.Event()
    sim.receipts = [LOST]
    mid = seeded(client, sim)
    box = {}

    async def hook(_ws, _frame):
        box["frame"] = True
        await stuck.wait()
        return True

    sim.hooks["prompt.resolve_unknown"] = hook

    async def scenario(h):
        try:
            task = asyncio.create_task(h.worker.gesture(mid, "resolve_lost"))
            await until(lambda: box.get("frame"), "the frame left")
            await h.worker.stop()
            box["out"] = await task
        finally:
            stuck.set()

    harness = drive(client, settings, sim, scenario)
    assert box["out"] == Outcome("unknown", "turn_lost", 202)
    assert state(client, mid) == ("unknown", "turn_lost")
    assert harness.open_connections() == 0 and "session.detach" not in harness.methods()


# --- L4, L5: what is not lost, what is not ours ------------------------------------------------


@pytest.mark.parametrize("status", ["queued", "started"])
def test_a_turn_not_lost_any_more_is_a_409_and_nothing_is_written(client, settings, status):
    sim = Sim()
    sim.receipts = [{"status": status, "execution_generation": 3}]
    mid = seeded(client, sim)
    harness, out = close(client, settings, sim, mid)
    assert refusal(out) == (409, "turn_not_lost") and sim.resolves == []
    assert state(client, mid) == ("unknown", "turn_lost") and harness.open_connections() == 0


@pytest.mark.parametrize("generation", [None, True, "3"])
def test_a_lost_turn_without_a_generation_is_a_503_gateway_protocol(
        client, settings, generation):
    sim = Sim()
    sim.receipts = [{"status": "unknown", "execution_generation": generation}]
    mid = seeded(client, sim)
    _harness, out = close(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_protocol") and sim.resolves == []
    assert state(client, mid) == ("unknown", "turn_lost")


def test_a_refusal_is_a_503_and_nothing_is_written(client, settings, caplog):
    sim = Sim()
    sim.receipts = [LOST]
    sim.refuse["prompt.resolve_unknown"] = "internal_error"
    mid = seeded(client, sim)
    with caplog.at_level("DEBUG"):
        _harness, out = close(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_refused") and "internal_error" not in out.message
    assert state(client, mid) == ("unknown", "turn_lost")
    assert not [r for r in caplog.records if "internal_error" in r.getMessage()
                or AID in r.getMessage()]


@pytest.mark.parametrize("name", ["lost", "answered"])
def test_a_closed_message_is_answered_as_it_is(client, settings, name):
    sim = Sim()
    mid = seeded(client, sim, name, None)
    harness, out = close(client, settings, sim, mid)
    assert out == Outcome(name, None) and harness.rig.attaches == []


@pytest.mark.parametrize(("name", "code"), [
    ("queued", None), ("submitting", None), ("failed", "gateway_down"), ("admitted", None),
    ("cancelled", "turn_interrupted"), ("failed_after_submit", "turn_failed"),
    ("abandoned", None), ("unknown", "reply_timeout"), ("unknown", "foreign_rows"),
    ("unknown", "submit_lost"), ("unknown", "gateway_refused"), ("unknown", "restart_in_flight"),
    ("unknown", None),
])
def test_any_other_state_or_code_is_a_409_wrong_state(client, settings, name, code):
    sim = Sim()
    mid = seeded(client, sim, name, code)
    harness, out = close(client, settings, sim, mid)
    assert refusal(out) == (409, "wrong_state") and harness.rig.attaches == []
    assert state(client, mid) == (name, code) and sim.resolves == []


def test_an_incoming_message_is_not_found_by_the_gesture(client, settings):
    sim = Sim()
    chat = new_thread(client)
    incoming = seed_out(client, chat, "received", direction="in")
    harness, out = close(client, settings, sim, incoming)
    assert refusal(out) == (404, "not_found") and harness.rig.attaches == []  # the route: 409


def test_a_thread_without_a_session_is_a_503_before_any_connection(client, settings):
    sim = Sim()
    mid = seeded(client, sim)
    raw(client, "UPDATE chat_threads SET hermes_session_id = NULL")
    harness, out = close(client, settings, sim, mid)
    assert refusal(out) == (503, "gateway_session_id") and harness.rig.attaches == []


def test_a_gesture_in_flight_on_the_message_is_a_409_gesture_pending(client, settings):
    sim = Sim()
    sim.receipts = [LOST]
    mid = seeded(client, sim)

    async def scenario(h):
        gate, entered = asyncio.Event(), asyncio.Event()

        async def hold(_ws, _frame):
            entered.set()
            await gate.wait()
            return False

        sim.hooks["prompt.resolve_unknown"] = hold
        first = asyncio.create_task(h.worker.gesture(mid, "resolve_lost"))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            assert refusal(await attempt(h.worker, mid, "resolve_lost")) == (
                409, "gesture_pending")
        finally:
            gate.set()  # also when the assertion fails: the first gesture ends, no hang
        assert (await first).state == "answered"

    drive(client, settings, sim, scenario)
    assert len(sim.resolves) == 1
