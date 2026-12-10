"""Relire an `unknown` message (plan lot 2 PR 4b-ii, H6, H7; cases K1 to K6): what the receipt
says is written, never a `prompt.submit` leaves, the turn still going gets its wait back on the
connection of the gesture, and nothing is written for a message that cannot be read."""

import asyncio
import threading

import pytest
from chat_worker_support import Harness, until
from chats_support import forbid_processes, raw, scalar
from readback_support import MAX_MINUTES, attempt, minutes, settings_of
from sender_support import VirtualClock
from worker_support import START, Sim, inbound, seed_wait, state

from nexus.chats import gateway_cli, states, turns, waiter
from nexus.chats import gesture_runner as runner
from nexus.chats.gesture_runner import Outcome


@pytest.fixture
def settings(tmp_path):
    return settings_of(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


@pytest.fixture(autouse=True)
def short_intervals(monkeypatch):
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)


def run(client, settings, sim, scenario, **options):
    async def main():
        async with Harness(client, settings, sim, **options) as harness:
            await scenario(harness)
            await until(lambda: harness.open_connections() == 0 or harness.worker.waiting,
                        "the connections of the gesture are closed")
            return harness
    return asyncio.run(main())


def readback(client, settings, sim, mid, **options):
    """Run the gesture once; returns the harness and the outcome (or its `GestureError`)."""
    box = {}

    async def scenario(h):
        box["out"] = await attempt(h.worker, mid)

    return run(client, settings, sim, scenario, **options), box["out"]


def seeded(client, sim, code="reply_timeout", **kwargs):
    return seed_wait(client, sim, state="unknown", code=code, at=START, **kwargs)[1]


# --- K1: a terminal receipt settles the turn ------------------------------------------------

OUTCOMES = [
    ("completed", ("answered", None), 1),
    ("failed", ("failed_after_submit", "turn_failed"), 1),
    ("interrupted", ("cancelled", "turn_interrupted"), 1),
    ("cancelled", ("cancelled", "turn_interrupted"), 1),
]


@pytest.mark.parametrize("code", ["reply_timeout", "foreign_rows"])
@pytest.mark.parametrize(("outcome", "written", "replies"), OUTCOMES)
def test_a_terminal_receipt_settles_the_turn(client, settings, code, outcome, written, replies):
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": outcome}]
    mid = seeded(client, sim, code)
    harness, out = readback(client, settings, sim, mid)
    assert state(client, mid) == written
    assert out == Outcome(*written, wrote=True)
    assert inbound(client) == replies
    methods = harness.methods()
    assert methods[:3] == ["runtime.describe", "session.resume", "prompt.receipt"]
    assert "session.transcript" in methods and methods[-1] == "session.detach"
    assert "prompt.submit" not in methods


# --- K2, K3: a receipt that does not settle recodes the code ---------------------------------


def test_an_unknown_receipt_recodes_turn_lost(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "unknown"}]
    mid = seeded(client, sim)
    _harness, out = readback(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "turn_lost")
    assert out == Outcome("unknown", "turn_lost", wrote=True)
    assert "resolve_lost" in states.actions_for("unknown", "turn_lost")  # served from PR 4c on


@pytest.mark.parametrize("code", ["reply_timeout", "foreign_rows"])
def test_an_unknown_receipt_recodes_from_both_codes(client, settings, code):
    sim = Sim()
    sim.receipts = [{"status": "unknown"}]
    mid = seeded(client, sim, code)
    readback(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "turn_lost")


def test_an_ambiguous_turn_recodes_foreign_rows_and_stores_nothing(client, settings):
    sim = Sim()  # completed, but no reply of Helios: cannot be an answer
    mid = seeded(client, sim, replies=())
    _harness, out = readback(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "foreign_rows")
    assert out == Outcome("unknown", "foreign_rows", wrote=True) and inbound(client) == 0


def test_an_ambiguous_turn_from_foreign_rows_writes_nothing(client, settings, monkeypatch):
    sim = Sim()
    mid = seeded(client, sim, "foreign_rows", replies=())
    raw(client, "UPDATE chat_messages SET settled_at = NULL WHERE id = :i", i=mid)
    before = scalar(client, "SELECT count(*) FROM chat_messages")
    _harness, out = readback(client, settings, sim, mid)
    assert out == Outcome("unknown", "foreign_rows") and out.wrote is False
    assert state(client, mid) == ("unknown", "foreign_rows")
    assert scalar(client, "SELECT count(*) FROM chat_messages") == before


# --- K4: a turn still going gets its wait back ------------------------------------------------


@pytest.mark.parametrize("status", ["queued", "started"])
def test_a_turn_still_going_resumes_the_wait_on_the_same_connection(client, settings, status):
    sim = Sim()
    sim.receipts = [{"status": status}]
    clock = VirtualClock(START + minutes(5 * MAX_MINUTES))  # the old deadline is long gone
    mid = seeded(client, sim)
    admitted_at = scalar(client, "SELECT admitted_at FROM chat_messages WHERE id = :i", i=mid)
    seen = {}

    async def scenario(h):
        seen["out"] = await attempt(h.worker, mid)
        seen["floor"] = h.worker.deadlines.get(mid)
        seen["waiting"] = h.worker.waiting
        seen["attaches"] = len(h.rig.attaches)
        await asyncio.sleep(0.4)  # polls go on: the floor keeps the wait alive
        seen["polls"] = sim.polls
        seen["state"] = state(client, mid)
        sim.receipts = [{"status": "terminal", "outcome": "completed"}]  # then the turn ends
        await until(lambda: state(client, mid) == ("answered", None), "the answer is stored")
        await h.worker.join()  # the cleanup of the wait ends before anything is read
        seen["after"] = (dict(h.worker.deadlines), len(h.rig.attaches), inbound(client))

    run(client, settings, sim, scenario, clock=clock)
    assert seen["out"] == Outcome("admitted", None, wrote=True)
    assert seen["floor"] == clock.now() + minutes(MAX_MINUTES) and seen["waiting"] == {mid}
    assert seen["attaches"] == 1  # the wait keeps the connection of the gesture
    assert seen["polls"] >= 3 and seen["state"] == ("admitted", None)
    assert scalar(client, "SELECT admitted_at FROM chat_messages WHERE id = :i",
                  i=mid) == admitted_at
    assert seen["after"] == ({}, 1, 1)  # one connection in all, floor forgotten, reply stored


def test_the_resumed_wait_ends_at_the_floor(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    clock = VirtualClock(START + minutes(5 * MAX_MINUTES))
    mid = seeded(client, sim)

    async def scenario(h):
        assert (await attempt(h.worker, mid)).state == "admitted"
        await asyncio.sleep(0.2)
        assert state(client, mid) == ("admitted", None)
        clock.advance(MAX_MINUTES * 60 + 1)  # past the instant of the readback + the maximum
        await h.worker.join()

    run(client, settings, sim, scenario, clock=clock)
    assert state(client, mid) == ("unknown", "reply_timeout")
    assert sim.submits == []


def test_the_reply_is_stored_from_the_same_cursor(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}, {"status": "terminal", "outcome": "completed"}]
    before = (
        {"row_kind": "message", "role": "user", "row_id": 1, "text": "avant", "display_kind": None},
        {"row_kind": "message", "role": "assistant", "row_id": 2, "text": "réponse d'avant",
         "display_kind": None},
    )
    mid = seeded(client, sim, before=before)
    cursor = scalar(client, "SELECT transcript_cursor FROM chat_threads")

    async def scenario(h):
        assert (await attempt(h.worker, mid)).state == "admitted"
        await h.worker.join()

    run(client, settings, sim, scenario)
    assert state(client, mid) == ("answered", None) and inbound(client) == 1
    assert scalar(client, "SELECT transcript_cursor FROM chat_threads") == cursor  # never moved


# --- K5: no slot, no wait -----------------------------------------------------------------------


def test_without_a_free_slot_the_message_stays_unknown(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    mid = seeded(client, sim)
    box = {}

    async def scenario(h):
        for _ in range(4):
            assert h.worker.slots.take()
        box["out"] = await attempt(h.worker, mid)
        box["claimed"] = (set(h.worker._claimed), dict(h.worker.deadlines), h.worker.slots.free)

    harness = run(client, settings, sim, scenario)
    assert (box["out"].status, box["out"].code) == (409, "chat_capacity")
    assert state(client, mid) == ("unknown", "reply_timeout")
    assert box["claimed"] == (set(), {}, 0)  # nothing reserved, no slot taken by the gesture
    assert harness.open_connections() == 0 and harness.worker.waiting == set()


# --- K6: never two waits for a message -----------------------------------------------------------


def test_a_tick_between_the_write_and_the_adoption_opens_no_second_wait(
        client, settings, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    mid = seeded(client, sim)
    real = runner.Run.write
    ticked = []

    async def write(self, work, record=None):
        result = await real(self, work, record)
        if self.message_id == mid and not ticked:
            ticked.append(1)  # the message is `admitted`, the wait not registered yet
            await self.worker.tick()
        return result

    monkeypatch.setattr(runner.Run, "write", write)

    async def scenario(h):
        assert (await attempt(h.worker, mid)).state == "admitted"
        await asyncio.sleep(0.2)
        assert h.worker.waiting == {mid} and h.worker.slots.free == h.worker.slots.size - 1
        assert len(h.rig.attaches) == 1

    run(client, settings, sim, scenario)
    assert ticked == [1]


# --- the states a gesture reads under its guard ----------------------------------------------


@pytest.mark.parametrize("code", ["submit_lost", "gateway_refused", "restart_in_flight", None])
def test_a_code_without_an_admission_is_never_read(client, settings, code):
    sim = Sim()
    mid = seeded(client, sim, code)
    harness, out = readback(client, settings, sim, mid)
    assert (out.status, out.code) == (409, "wrong_state")
    assert harness.rig.attaches == [] and state(client, mid) == ("unknown", code)


@pytest.mark.parametrize("name", ["answered", "cancelled", "failed_after_submit", "admitted"])
def test_a_message_already_read_is_answered_as_it_is(client, settings, name):
    sim = Sim()
    mid = seed_wait(client, sim, state=name, at=START)[1]
    harness, out = readback(client, settings, sim, mid)
    assert out == Outcome(name, None) and harness.rig.attaches == []


@pytest.mark.parametrize("name", ["queued", "submitting", "failed", "lost", "abandoned"])
def test_any_other_state_is_refused_without_a_connection(client, settings, name):
    sim = Sim()
    mid = seed_wait(client, sim, state=name, at=START)[1]
    harness, out = readback(client, settings, sim, mid)
    assert (out.status, out.code) == (409, "wrong_state") and harness.rig.attaches == []


def test_a_message_deleted_meanwhile_is_a_404(client, settings):
    sim = Sim()
    harness, out = readback(client, settings, sim, 987654)
    assert (out.status, out.code) == (404, "not_found") and harness.rig.attaches == []


# --- K10 and the stop: a resumed wait that never started --------------------------------------


def assert_nothing_left(h, mid) -> None:
    assert h.worker.waiting == set() and h.worker._claimed == set()
    assert h.worker.deadlines == {} and h.worker.slots.free == h.worker.slots.size


def test_a_stop_after_the_commit_is_a_202_admitted_and_a_restart_loses_only_the_extension(
        client, settings, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    clock = VirtualClock(START + minutes(5 * MAX_MINUTES))
    mid = seeded(client, sim)
    real = runner.Run.write
    box = {}

    async def write(self, work, record=None):
        result = await real(self, work, record)
        self.worker._stopped = True  # the stop began right after the commit
        return result

    monkeypatch.setattr(runner.Run, "write", write)

    async def scenario(h):
        box["out"] = await attempt(h.worker, mid)
        await until(lambda: h.open_connections() == 0, "the socket is closed")
        box["methods"] = h.methods()
        assert_nothing_left(h, mid)

    run(client, settings, sim, scenario, clock=clock)
    assert box["out"] == Outcome("admitted", None, 202, True)
    assert state(client, mid) == ("admitted", None)
    assert "session.detach" not in box["methods"]  # closed, not detached
    monkeypatch.setattr(runner.Run, "write", real)
    seen = []

    async def restart(h):  # a new process: the floor is gone, the wait starts from admitted_at
        await h.worker.tick()
        await h.worker.join()
        seen.append(h.methods())

    run(client, settings, Sim(), restart, clock=clock)
    assert state(client, mid) == ("unknown", "reply_timeout") and seen == [[]]  # no frame at all


def test_a_stop_during_the_write_gives_the_validated_state_and_frees_the_reservation(
        client, settings, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    mid = seeded(client, sim)
    inside, go = threading.Event(), threading.Event()
    real = turns.resume_wait

    def held(session, *args):
        inside.set()
        assert go.wait(10)
        return real(session, *args)

    monkeypatch.setattr(turns, "resume_wait", held)
    box = {}

    async def scenario(h):
        gesture = asyncio.create_task(attempt(h.worker, mid))
        await until(inside.is_set, "the write is held")
        stopping = asyncio.create_task(h.worker.stop())
        await asyncio.sleep(0.05)  # the cancellation reaches the gesture, which waits for its write
        go.set()
        box["out"] = await gesture
        await stopping
        await until(lambda: h.open_connections() == 0, "the socket is closed")
        assert_nothing_left(h, mid)
        box["methods"] = h.methods()

    run(client, settings, sim, scenario)
    assert box["out"].state == "admitted" and box["out"].status == 202
    assert state(client, mid) == ("admitted", None) and "session.detach" not in box["methods"]


def test_a_message_that_already_waits_is_a_pending_gesture_not_a_second_wait(
        client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    mid = seeded(client, sim)

    async def scenario(h):
        assert h.worker.claim(mid, h.worker.env.clock.now()) is True
        error = await attempt(h.worker, mid)
        assert (error.status, error.code) == (409, "gesture_pending")
        h.worker.unclaim(mid)
        assert_nothing_left(h, mid)
        with pytest.raises(ValueError):
            h.worker.adopt(mid, None)  # no reservation: a programming error

    run(client, settings, sim, scenario)
    assert state(client, mid) == ("unknown", "reply_timeout")


def test_a_wait_refused_by_the_write_gives_everything_back(client, settings, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    mid = seeded(client, sim)
    box = {}
    real = runner.Run.write

    async def write(self, work, record=None):  # an abandon wins just before the write
        raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=mid)
        return await real(self, work, record)

    monkeypatch.setattr(runner.Run, "write", write)

    async def scenario(h):
        box["out"] = await attempt(h.worker, mid)
        await until(lambda: h.open_connections() == 0, "the socket is closed")
        assert_nothing_left(h, mid)

    run(client, settings, sim, scenario)
    assert box["out"] == Outcome("abandoned", "reply_timeout")  # what won is what is said
    assert state(client, mid)[0] == "abandoned"


# --- the state of the channel: what the opening of the connection met (spec §4.8) ------------


def test_the_opening_of_a_readback_tells_the_channel_state(client, settings):
    sim = Sim()
    mid = seeded(client, sim)
    observed = []

    async def scenario(h):
        h.rig.attach_errors = [gateway_cli.GatewayError("gateway_down")]
        failed = await attempt(h.worker, mid)
        assert (failed.status, failed.code) == (503, "gateway_down")
        assert observed == ["gateway_down"]
        assert (await attempt(h.worker, mid)).state == "answered"
        assert observed == ["gateway_down", None]

    run(client, settings, sim, scenario, observe=observed.append)


def test_a_session_resume_refused_after_the_opening_is_not_a_channel_failure(client, settings):
    sim = Sim()
    sim.refuse["session.resume"] = "unknown_session"
    mid = seeded(client, sim)
    observed = []

    async def scenario(h):
        error = await attempt(h.worker, mid)
        assert (error.status, error.code) == (503, "gateway_session_id")

    run(client, settings, sim, scenario, observe=observed.append)
    assert observed == [None]  # the connection opened: only that is told
