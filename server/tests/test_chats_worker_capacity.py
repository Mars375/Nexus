"""The four slots of the chat worker (plan lot 2 PR 3d-iii, G25; case D7): a message is taken only
when a connection of wait is free, the slot is kept from the preparation to the end of the wait,
and a message that finds none fails `chat_capacity` at its bound."""

import asyncio

import pytest
from chat_worker_support import Harness, answer_on_submit, until
from chats_support import chat_settings, forbid_processes, raw
from sender_support import seed_queued
from worker_support import START, Sim, seed_wait, state

from nexus.chats import loop as chat_loop
from nexus.chats import waiter


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def short_intervals(monkeypatch):
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def run(client, settings, sim, scenario, **options):
    async def main():
        async with Harness(client, settings, sim, **options) as harness:
            await scenario(harness)
            return harness
    return asyncio.run(main())


def waiting(client, sim, count: int) -> list[int]:
    """`count` admitted messages whose turn the gateway holds (`started` for ever)."""
    sim.receipts = [{"status": "started"}]
    return [seed_wait(client, sim, at=START, sid=f"20261208_101500_{i:06d}")[1]
            for i in range(count)]


# --- Slots -----------------------------------------------------------------------------------


def test_slots_hand_out_four_and_take_back():
    slots = chat_loop.Slots(4)
    assert [slots.take() for _ in range(5)] == [True, True, True, True, False]
    assert slots.free == 0
    slots.release()
    assert slots.free == 1 and slots.take() and not slots.take()


def test_a_slot_given_twice_is_a_bug():
    slots = chat_loop.Slots(2)
    with pytest.raises(ValueError):
        slots.release()


def test_the_capacity_is_the_one_of_the_api():
    from nexus.chats import store

    assert chat_loop.CAPACITY == store.CAPACITY == 4


# --- D7: at four waits, the fifth waits, then fails at its bound -----------------------------


def test_the_fifth_message_waits_then_fails_chat_capacity_at_its_bound(client, settings):
    sim = Sim()
    waiting(client, sim, 4)
    _chat, fifth = seed_queued(client)  # clicked at START

    async def scenario(h):
        await h.worker.tick()
        await until(lambda: h.gateway.connections == 4, "the four waits are connected")
        assert h.worker.slots.free == 0
        assert state(client, fifth) == ("queued", None)
        h.clock.advance(59)
        await h.worker.tick()
        assert state(client, fifth) == ("queued", None)  # its bound is not passed
        h.clock.advance(2)
        await h.worker.tick()
        assert state(client, fifth) == ("failed", "chat_capacity")
        assert h.gateway.connections == 4  # never a fifth connection
        assert h.open_connections() == 4

    harness = run(client, settings, sim, scenario)
    assert "prompt.submit" not in harness.methods() and "session.create" not in harness.methods()


def test_a_wait_that_ends_within_the_bound_lets_the_fifth_go(client, settings):
    sim = Sim()
    answer_on_submit(sim)
    ids = waiting(client, sim, 4)
    _chat, fifth = seed_queued(client)
    peak = []

    async def scenario(h):
        await h.worker.tick()
        h.clock.advance(30)
        await h.worker.tick()
        assert state(client, fifth) == ("queued", None)
        raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=ids[0])
        await until(lambda: h.worker.slots.free == 1, "a gesture ended a wait")
        await h.worker.tick()
        peak.append(h.open_connections())
        assert state(client, fifth)[0] != "queued"
        assert h.worker.slots.free == 0
        peak.append(h.gateway.connections - h.gateway.closed)

    harness = run(client, settings, sim, scenario)
    assert harness.methods().count("prompt.submit") == 1
    assert max(peak) <= chat_loop.CAPACITY


def test_a_slot_freed_after_the_bound_does_not_send_a_message_that_waited_for_it(
        client, settings):
    # The slot frees between its bound and the next pass: it fails `chat_capacity` (the cause),
    # it is not taken for a send that would only end `gateway_timeout`.
    sim = Sim()
    ids = waiting(client, sim, 4)
    _chat, fifth = seed_queued(client)

    async def scenario(h):
        await h.worker.tick()
        await until(lambda: h.gateway.connections == 4, "the four waits are connected")
        await h.worker.tick()  # refused a slot, its bound not passed
        h.clock.advance(61)
        raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=ids[0])
        await until(lambda: h.worker.slots.free == 1, "a gesture ended a wait")
        await h.worker.tick()
        assert state(client, fifth) == ("failed", "chat_capacity")
        assert h.gateway.connections == 4

    harness = run(client, settings, sim, scenario)
    assert "session.create" not in harness.methods()


def test_a_failed_capacity_check_still_ends_chat_capacity(client, settings, monkeypatch):
    # The first `expire` of the message (a slot refused) fails: the catch-up must keep the
    # cause, not record `gateway_timeout`.
    from nexus.chats.sender import Sender

    sim = Sim()
    waiting(client, sim, 4)
    _chat, fifth = seed_queued(client)
    real, failed, late = Sender.expire, [], []

    async def expire(self, message_id, *, no_slot=False):
        if no_slot and late and not failed:
            failed.append(1)
            raise RuntimeError("sql")
        return await real(self, message_id, no_slot=no_slot)

    monkeypatch.setattr(Sender, "expire", expire)
    async def scenario(h):
        await h.worker.tick()
        await until(lambda: h.gateway.connections == 4, "the four waits are connected")
        await h.worker.tick()
        h.clock.advance(61)
        late.append(1)
        await h.worker.tick()
        assert failed == [1]
        assert state(client, fifth) == ("failed", "chat_capacity")

    run(client, settings, sim, scenario)


def test_a_message_gone_from_the_queue_is_forgotten(client, settings):
    sim = Sim()
    waiting(client, sim, 4)
    _chat, fifth = seed_queued(client)

    async def scenario(h):
        await h.worker.tick()
        await until(lambda: h.gateway.connections == 4, "the four waits are connected")
        await h.worker.tick()
        assert h.worker._refused == {fifth}
        raw(client, "DELETE FROM chat_messages WHERE id = :i", i=fifth)
        await h.worker.tick()
        assert h.worker._refused == set()

    run(client, settings, sim, scenario)


def test_five_admitted_messages_resume_four_then_the_fifth_when_a_slot_is_free(
        client, settings):
    sim = Sim()
    ids = waiting(client, sim, 5)

    async def scenario(h):
        await h.worker.tick()
        await until(lambda: h.gateway.connections == 4, "four waits are connected")
        await asyncio.sleep(0.05)  # a fifth, if one started, would be connected by now
        assert len(h.worker.waiting) == 4 and h.gateway.connections == 4
        left = ({*ids} - h.worker.waiting).pop()
        gone = next(iter(h.worker.waiting))
        raw(client, "UPDATE chat_messages SET state = 'abandoned' WHERE id = :i", i=gone)
        await until(lambda: h.worker.slots.free == 1, "a wait ended")
        await h.worker.tick()
        assert left in h.worker.waiting and len(h.worker.waiting) == 4

    run(client, settings, sim, scenario)


# --- the slot is kept from the preparation to the end of the wait ---------------------------


def test_the_slot_is_held_during_the_preparation_and_given_back_when_the_send_fails(
        client, settings):
    sim = Sim()
    _chat, mid = seed_queued(client)
    seen = []

    async def on_create(_ws, _frame):
        seen.append(harness_slots())
        return False

    sim.hooks["session.create"] = on_create
    sim.refuse["prompt.submit"] = "queue_full"  # a refusal after the frame: `unknown`

    async def scenario(h):
        nonlocal harness_slots
        harness_slots = lambda: h.worker.slots.free  # noqa: E731
        await h.worker.tick()
        assert state(client, mid) == ("unknown", "gateway_refused")
        assert h.worker.slots.free == chat_loop.CAPACITY and h.worker.waiting == set()

    harness_slots = None
    run(client, settings, sim, scenario)
    assert seen == [chat_loop.CAPACITY - 1]


def test_a_message_that_failed_before_the_frame_does_not_keep_a_slot(client, settings):
    from nexus.chats.gateway_cli import GatewayError

    sim = Sim()
    _chat, mid = seed_queued(client)

    async def scenario(h):
        h.rig.attach_errors = [GatewayError("gateway_outdated")]
        await h.worker.tick()
        assert state(client, mid) == ("failed", "gateway_outdated")
        assert h.worker.slots.free == chat_loop.CAPACITY

    run(client, settings, sim, scenario)
