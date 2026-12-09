"""The shutdown of the chat worker (plan lot 2 PR 3d-iii, G25, D21): `stop` closes the sockets
without `session.detach`, leaves the messages as they are and really waits for what runs in a
thread (a write, an `attach`) before the engine is disposed. Each wait is proved by a thread
that only ends after `stop` has begun: without the wait, `stop` would return first."""

import asyncio
import logging
import threading

import pytest
from chat_worker_support import Harness, answer_on_submit, until
from chats_support import chat_settings, forbid_processes
from gateway_support import answer, calls, make_fake_gateway, payload, release, ticket
from process_support import alive, wait_until
from sender_support import seed_queued
from worker_support import START, Sim, seed_wait, state

from nexus.chats import gateway_cli, link, waiter
from nexus.chats import loop as chat_loop
from nexus.chats.gateway_cli import GatewayError

LATER = 0.05  # real seconds: a thread is let go after `stop` began; correct code waits for it


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def short_intervals(monkeypatch):
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)


@pytest.fixture
def real_attach():
    """Asks for the real `attach`, which starts the fake binary: no ban on processes."""


@pytest.fixture(autouse=True)
def no_process(request, monkeypatch):
    if "real_attach" not in request.fixturenames:
        forbid_processes(monkeypatch)


def run(client, settings, sim, scenario, **options):
    async def main():
        async with Harness(client, settings, sim, **options) as harness:
            await scenario(harness)
            return harness
    return asyncio.run(main())


async def settled(harness) -> None:
    """A socket the worker closed is seen closed by the gateway by now."""
    await until(lambda: harness.open_connections() == 0, "the sockets are closed")


# --- D21: the sockets are closed, nothing is detached, the message stays admitted -----------


def test_stop_during_a_wait_closes_the_socket_without_detach_and_leaves_admitted(
        client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim, at=START)

    async def scenario(h):
        await h.worker.tick()
        while sim.polls < 2:  # the wait is on, attached, polling
            await asyncio.sleep(0.01)
        assert h.open_connections() == 1
        await h.worker.stop()
        await settled(h)
        assert h.worker.waiting == set() and h.worker.slots.free == chat_loop.CAPACITY

    harness = run(client, settings, sim, scenario)
    assert state(client, mid) == ("admitted", None)
    assert "session.detach" not in harness.methods()


def test_stop_during_a_send_leaves_the_message_queued_and_closes_the_socket(
        client, settings, monkeypatch):
    monkeypatch.setattr(chat_loop, "POLL_SECONDS", 0.01)  # after the start of the app's own
    sim = Sim()
    _chat, mid = seed_queued(client)
    reached, gate = [], asyncio.Event()

    async def on_create(_ws, _frame):
        reached.append(1)
        await gate.wait()  # the gateway does not answer `session.create` until the test ends
        return True

    sim.hooks["session.create"] = on_create

    async def scenario(h):
        h.worker.start()
        while not reached:
            await asyncio.sleep(0.01)
        assert h.open_connections() == 1
        try:
            await h.worker.stop()
            await settled(h)
        finally:
            gate.set()  # a failing check must not leave the gateway's handler hanging

    harness = run(client, settings, sim, scenario)
    assert state(client, mid) == ("queued", None)
    assert "prompt.submit" not in harness.methods() and "session.detach" not in harness.methods()


def test_a_link_handed_to_a_wait_that_never_started_is_closed(client, settings):
    # The task of the wait is cancelled before its first step: its own `finally` never runs, so
    # the worker closes what it handed over.
    sim = Sim()
    answer_on_submit(sim)
    _chat, mid = seed_queued(client)

    async def scenario(h):
        await h.worker.tick()
        assert h.open_connections() == 1 and h.worker.waiting == {mid}
        await h.worker.stop()  # no yield since the hand over
        await settled(h)

    run(client, settings, sim, scenario)
    assert state(client, mid) == ("admitted", None)


def test_stop_waits_for_the_waits_to_finish_their_cleanup(client, settings, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, _mid = seed_wait(client, sim, at=START)
    cleaned = []
    real = waiter.Waiter._release

    async def slow(self):
        await asyncio.sleep(LATER)  # cleanup that outlasts the cancellation
        cleaned.append(1)
        await real(self)

    monkeypatch.setattr(waiter.Waiter, "_release", slow)

    async def scenario(h):
        await h.worker.tick()
        while sim.polls < 1:
            await asyncio.sleep(0.01)
        await h.worker.stop()
        assert cleaned == [1]  # `stop` returned once the wait had ended, not before

    run(client, settings, sim, scenario)


def test_an_attach_reaching_the_gate_while_stop_is_still_cancelling_is_refused(
        client, settings, monkeypatch):
    # `stop` is held in its cancellation phase by a slow cleanup: the door of `attach` is
    # already shut, so a thread that only now reaches it spawns nothing.
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    seed_wait(client, sim, at=START)
    gate = asyncio.Event()
    real = waiter.Waiter._release

    async def slow(self):
        await gate.wait()
        await real(self)

    monkeypatch.setattr(waiter.Waiter, "_release", slow)

    async def scenario(h):
        await h.worker.tick()
        await until(lambda: sim.polls >= 1, "the wait is polling")
        attaches = len(h.rig.attaches)
        stopping = asyncio.create_task(h.worker.stop())
        for _ in range(5):
            await asyncio.sleep(0)
        try:
            with pytest.raises(link.Stopping):
                await asyncio.to_thread(h.worker.env.attach, settings)
            assert len(h.rig.attaches) == attaches
        finally:
            gate.set()
            await stopping

    run(client, settings, sim, scenario)


def test_a_stop_cancelled_during_the_cancellation_phase_lets_the_waits_finish_their_cleanup(
        client, settings, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    seed_wait(client, sim, at=START)  # a resumed wait: its link is not owned by the worker
    cleaned, entered = [], []
    real = waiter.Waiter._release

    async def slow(self):
        entered.append(1)
        await asyncio.sleep(LATER)
        cleaned.append(1)
        await real(self)

    monkeypatch.setattr(waiter.Waiter, "_release", slow)

    async def scenario(h):
        await h.worker.tick()
        await until(lambda: sim.polls >= 1, "the wait is polling")
        stopping = asyncio.create_task(h.worker.stop())
        await until(lambda: entered, "the wait is cleaning up")
        stopping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopping
        assert cleaned == [1]  # the cleanup was not cancelled a second time
        await settled(h)

    run(client, settings, sim, scenario)


def test_the_attach_gate_is_shut_before_the_write_flag_goes_up(client, settings):
    # A thread can reach `Attaching.enter` between the two synchronous calls of `stop`: the
    # gate must already be shut when `Db.stop` runs, not just before the first await.
    reached = []

    async def scenario(h):
        original = h.worker.db.stop

        def spy():
            reached.append(h.worker._attaching.enter())
            original()

        h.worker.db.stop = spy
        await h.worker.stop()

    run(client, settings, Sim(), scenario)
    assert reached == [False]


def test_no_write_starts_once_stop_has_begun(client, settings):
    async def scenario(h):
        await h.worker.stop()
        with pytest.raises(link.Stopping):
            await h.worker.db.run(lambda session: None)

    run(client, settings, Sim(), scenario)


def test_a_pass_that_meets_the_stop_is_silent(client, settings, caplog):
    # The flag of `Db` is up while the worker is not yet marked stopped: the pass ends in
    # silence, it is not a failed pass.
    _chat, mid = seed_queued(client)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        h.worker.db.stop()
        await h.worker.tick()

    harness = run(client, settings, Sim(), scenario)
    assert state(client, mid) == ("queued", None) and harness.rig.attaches == []
    assert not [r for r in caplog.records if r.name == "nexus.chats"]


def test_a_stop_cancelled_while_closing_still_closes_the_rest_and_drains(
        client, settings, monkeypatch):
    # Two waits whose tasks never started: `stop` closes their connections itself. Cancelled
    # in the first close, it still closes the second and waits for the threads.
    sim = Sim()
    answer_on_submit(sim)
    first, second = seed_queued(client)[1], seed_queued(client)[1]
    entered = []
    real = link.Link.close

    async def close(self):
        entered.append(1)
        if len(entered) == 1:
            try:
                await asyncio.sleep(3600)  # until `stop` is cancelled
            finally:
                await real(self)
        else:
            await real(self)

    async def scenario(h):
        for mid in (first, second):  # handed over, and the task of the wait not yet started
            h.worker._owned[mid] = await h.worker.sender.send(mid)
        assert h.open_connections() == 2
        monkeypatch.setattr(link.Link, "close", close)
        stopping = asyncio.create_task(h.worker.stop())
        await until(lambda: entered, "`stop` is closing the first connection")
        stopping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopping
        await settled(h)  # both sockets closed
        with pytest.raises(link.Stopping):  # and the threads were waited for: the door is shut
            await asyncio.to_thread(h.worker.env.attach, settings)

    run(client, settings, sim, scenario)


def test_stop_is_idempotent_and_a_stopped_worker_does_nothing(client, settings):
    sim = Sim()
    _chat, mid = seed_queued(client)

    async def scenario(h):
        await h.worker.stop()
        await h.worker.stop()
        await h.worker.tick()  # nothing: no attach, no write

    harness = run(client, settings, sim, scenario)
    assert harness.rig.attaches == [] and state(client, mid) == ("queued", None)


# --- stop waits for the write in progress (the engine is disposed after it) -----------------


def test_stop_waits_for_the_write_in_progress(client, settings):
    sim = Sim()
    entered, let_go, finished = threading.Event(), threading.Event(), []

    def slow(_session):
        entered.set()
        let_go.wait(10)
        finished.append(1)

    async def scenario(h):
        write = asyncio.create_task(h.worker.db.run(slow))
        await asyncio.to_thread(entered.wait, 5)
        asyncio.get_running_loop().call_later(LATER, let_go.set)
        await h.worker.stop()
        assert finished == [1]  # `stop` returned only once the write had ended
        await write

    run(client, settings, sim, scenario)


def test_stop_goes_on_waiting_after_its_first_bound(client, settings, monkeypatch, caplog):
    monkeypatch.setattr(chat_loop, "STOP_SECONDS", 0.01)
    caplog.set_level(logging.WARNING)
    sim = Sim()
    entered, let_go, finished = threading.Event(), threading.Event(), []

    def slow(_session):
        entered.set()
        let_go.wait(10)
        finished.append(1)

    async def scenario(h):
        write = asyncio.create_task(h.worker.db.run(slow))
        await asyncio.to_thread(entered.wait, 5)
        asyncio.get_running_loop().call_later(10 * LATER, let_go.set)
        await h.worker.stop()
        assert finished == [1]
        await write

    run(client, settings, sim, scenario)
    assert "chat : écriture encore en cours à l'arrêt" in [r.getMessage() for r in caplog.records]


# --- stop waits for the blocking `attach` threads -------------------------------------------


def test_stop_waits_for_an_attach_in_its_thread(client, settings, monkeypatch):
    monkeypatch.setattr(chat_loop, "POLL_SECONDS", 0.01)
    sim = Sim()
    started, let_go, ended = threading.Event(), threading.Event(), []
    _chat, mid = seed_queued(client)

    def slow_attach(_settings):
        started.set()
        let_go.wait(10)
        ended.append(1)
        raise GatewayError("gateway_down")

    async def scenario(h):
        h.worker.start()
        await asyncio.to_thread(started.wait, 5)
        asyncio.get_running_loop().call_later(LATER, let_go.set)
        await h.worker.stop()
        assert ended == [1]  # no thread is left running past `stop`

    run(client, settings, sim, scenario, attach=slow_attach)
    assert state(client, mid) == ("queued", None)


def test_attach_runs_in_a_thread_outside_the_database_lock(client, settings):
    sim = Sim()
    entered, let_go, threads = threading.Event(), threading.Event(), []
    _chat, mid = seed_queued(client)

    def slow_attach(_settings):
        threads.append(threading.get_ident())
        entered.set()
        let_go.wait(10)
        raise GatewayError("gateway_down")

    async def scenario(h):
        task = asyncio.create_task(h.worker.tick())
        await asyncio.to_thread(entered.wait, 5)
        # The loop is free and the lock of the worker is not held while `attach` blocks.
        assert await asyncio.wait_for(h.worker.db.run(lambda session: 1), 2) == 1
        assert threads[0] != threading.get_ident()
        let_go.set()
        await asyncio.wait_for(task, 10)

    run(client, settings, sim, scenario, attach=slow_attach)
    assert state(client, mid) == ("failed", "gateway_down")


def test_an_attach_that_starts_after_stop_is_refused(client, settings):
    sim = Sim()

    async def scenario(h):
        await h.worker.stop()
        with pytest.raises(link.Stopping):
            await asyncio.to_thread(h.worker.env.attach, settings)
        assert h.rig.attaches == []

    run(client, settings, sim, scenario)


def test_stopping_during_the_real_attach_leaves_no_process(
        tmp_path, client, real_attach, monkeypatch):
    monkeypatch.setattr(chat_loop, "POLL_SECONDS", 0.01)
    fake = make_fake_gateway(tmp_path / "fake", answer(payload(ticket()), hold=True))
    real = chat_settings(tmp_path, hermes_bin=str(fake))
    _chat, mid = seed_queued(client)

    async def scenario(h):
        h.worker.start()
        await asyncio.to_thread(wait_until, lambda: bool(calls(fake)), "attach started")
        asyncio.get_running_loop().call_later(LATER, release, fake)
        await h.worker.stop()
        [call] = calls(fake)
        assert not alive(call["pid"])  # `stop` returned after the thread of `attach` ended

    run(client, real, Sim(), scenario, attach=gateway_cli.attach)
    assert state(client, mid) == ("queued", None)
