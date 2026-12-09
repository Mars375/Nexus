"""Shutdown, errors and ownership of the connection in the sender (plan lot 2 PR 3d-ii): every
path that leaves the send open with an OPEN connection, and the blocking `attach`."""

import asyncio
import logging
import threading

import pytest
from chats_support import chat_settings, forbid_processes
from gateway_support import answer, calls, make_fake_gateway, payload, release, ticket
from process_support import alive, wait_until
from sender_support import VirtualClock, open_count, run_send, seed_queued
from sqlalchemy import text
from worker_support import Rig, Sim, state

from nexus.chats import gateway_cli, link, turns
from nexus.chats.channel import ChannelProbe
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.link import Db, Env, open_link
from nexus.chats.sender import Sender, read_queued


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def detaches(rig) -> int:
    return rig.methods().count("session.detach")


# --- shutdown after the take: `submitting`, socket closed, no detach -----------------------


def test_a_stop_after_the_frame_leaves_submitting_and_closes_the_socket(
        client, settings, no_process):
    sim = Sim()
    holder = {}

    async def stop_then_answer(_ws, _frame):
        holder["rig"].db.stop()  # the worker is stopping: the next write is refused
        return False

    sim.hooks["prompt.submit"] = stop_then_answer

    async def scenario(rig, _sender):
        holder["rig"] = rig

    _chat, mid = seed_queued(client)
    with pytest.raises(link.Stopping):
        run_send(client, settings, sim, mid, VirtualClock(), scenario=scenario)
    assert state(client, mid) == ("submitting", None)  # `unknown` at the next start
    assert len(sim.submits) == 1


def test_cancelled_after_the_frame_closes_the_socket_without_detach(
        client, settings, no_process):
    sim = Sim()
    gate, over = asyncio.Event(), asyncio.Event()

    async def hold(_ws, _frame):
        gate.set()
        await over.wait()  # no answer: the sender waits for the admission
        return True

    sim.hooks["prompt.submit"] = hold
    _chat, mid = seed_queued(client)

    async def main():
        async with Rig(client, settings, sim) as rig:
            task = asyncio.create_task(Sender(rig.env(VirtualClock())).send(mid))
            await asyncio.wait_for(gate.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0.1)
            rig.open_at_return = open_count(rig.gateway)
            over.set()  # frees the handler of the fake gateway
            return rig

    rig = asyncio.run(main())
    assert state(client, mid) == ("submitting", None)
    assert rig.open_at_return == 0 and detaches(rig) == 0


def test_cancelled_before_the_take_leaves_queued_and_closes_the_socket(
        client, settings, no_process):
    sim = Sim()
    sim.sessions["20261208_101500_a1b2c3"] = []
    gate, over = asyncio.Event(), asyncio.Event()

    async def hold(_ws, _frame):
        gate.set()
        await over.wait()
        return True

    sim.hooks["session.transcript"] = hold
    _chat, mid = seed_queued(client, sid="20261208_101500_a1b2c3", profile="default")

    async def main():
        async with Rig(client, settings, sim) as rig:
            task = asyncio.create_task(Sender(rig.env(VirtualClock())).send(mid))
            await asyncio.wait_for(gate.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0.1)
            rig.open_at_return = open_count(rig.gateway)
            over.set()  # frees the handler of the fake gateway
            return rig

    rig = asyncio.run(main())
    assert state(client, mid) == ("queued", None) and sim.submits == []
    assert rig.open_at_return == 0 and detaches(rig) == 0


def test_cancelled_between_the_admission_and_the_hand_over_closes_the_socket(
        client, settings, no_process, monkeypatch):
    sim = Sim()
    original = turns.admit
    _chat, mid = seed_queued(client)

    def cancelling_admit(session, message_id, admission_id):
        done = original(session, message_id, admission_id)
        loop.call_soon_threadsafe(task.cancel)  # lands while the sender awaits this write
        threading.Event().wait(0.3)
        return done

    monkeypatch.setattr(turns, "admit", cancelling_admit)

    async def main():
        nonlocal loop, task
        loop = asyncio.get_running_loop()
        async with Rig(client, settings, sim) as rig:
            task = asyncio.create_task(Sender(rig.env(VirtualClock())).send(mid))
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0.1)
            rig.open_at_return = open_count(rig.gateway)
            return rig

    loop = task = None
    rig = asyncio.run(main())
    assert state(client, mid) == ("admitted", None) and rig.open_at_return == 0


def test_an_unexpected_failure_of_the_write_never_leaves_submitting(
        client, settings, no_process, monkeypatch):
    original = turns.admit
    boom = []

    def failing_admit(session, message_id, admission_id):
        if not boom:
            boom.append(1)
            raise RuntimeError("write failed")
        return original(session, message_id, admission_id)

    monkeypatch.setattr(turns, "admit", failing_admit)
    _chat, mid = seed_queued(client)
    with pytest.raises(RuntimeError):
        run_send(client, settings, Sim(), mid, VirtualClock())
    assert state(client, mid) == ("unknown", "submit_lost")


# --- errors of the open and create helpers: closed socket, no context, nothing leaked -------


def test_a_refused_create_closes_the_socket_and_leaks_no_context(client, settings, no_process):
    sim = Sim()
    sim.refuse["session.create"] = "marker_reason_zq"
    _chat, mid = seed_queued(client)
    caught = []

    async def main():
        async with Rig(client, settings, sim) as rig:
            row = await rig.db.run(lambda s: read_queued(s, mid))
            opened = await open_link(rig.env(VirtualClock()))
            try:
                await Sender(rig.env(VirtualClock()))._session(opened, row)
            except GatewayError as error:
                caught.append(error)
            finally:
                await opened.close()
            rig.open_at_return = open_count(rig.gateway)
            return rig

    asyncio.run(main())
    [error] = caught
    assert error.code == "gateway_session_id"
    assert error.__context__ is None and error.__cause__ is None
    assert "marker_reason_zq" not in repr(error) + str(error)


def test_a_refused_describe_closes_every_socket_and_logs_no_ticket(
        client, settings, no_process, caplog):
    sim = Sim()

    async def refuse(ws, frame):
        await sim._send(ws, frame, error={"code": -32000, "message": "no",
                                          "data": {"reason": "no"}})
        return True

    sim.hooks["runtime.describe"] = refuse
    _chat, mid = seed_queued(client)
    with caplog.at_level(logging.DEBUG):
        rig, link_ = run_send(client, settings, sim, mid, VirtualClock())
    assert link_ is None and rig.open_at_return == 0
    assert rig.gateway.connections == 3 and state(client, mid) == ("failed", "gateway_down")
    assert rig.ticket not in caplog.text


# --- the blocking attach: in a thread, outside the lock, and no process left behind ---------


def test_attach_runs_in_a_thread_outside_the_database_lock(client, settings, no_process):
    entered, freed = threading.Event(), threading.Event()
    _chat, mid = seed_queued(client)
    done = []

    def slow_attach(_settings):
        entered.set()
        freed.wait(10)
        raise GatewayError("gateway_down")

    async def main():
        db = Db(client.app.state.sessionmaker)
        env = Env(db, settings, slow_attach, VirtualClock())
        task = asyncio.create_task(Sender(env).send(mid))
        await asyncio.to_thread(entered.wait, 5)
        # The loop is free and the lock is not held while `attach` blocks.
        done.append(await asyncio.wait_for(db.run(
            lambda s: s.execute(text("SELECT 1")).scalar()), 2))
        freed.set()
        await asyncio.wait_for(task, 10)

    asyncio.run(main())
    assert done == [1]


def test_cancelling_during_attach_leaves_no_process(tmp_path, client, monkeypatch):
    fake = make_fake_gateway(tmp_path / "fake", answer(payload(ticket()), hold=True))
    settings = chat_settings(tmp_path, hermes_bin=str(fake))
    _chat, mid = seed_queued(client)

    async def main():
        env = Env(Db(client.app.state.sessionmaker), settings, gateway_cli.attach,
                  VirtualClock())
        task = asyncio.create_task(Sender(env).send(mid))
        await asyncio.to_thread(wait_until, lambda: bool(calls(fake)), "attach started")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release(fake)  # the thread of the blocking call ends by itself

    asyncio.run(main())
    [call] = calls(fake)
    wait_until(lambda: not alive(call["pid"]), "the fake attach has ended", timeout=15)
    assert state(client, mid) == ("queued", None)


# --- what the opening of a connection tells the channel state ------------------------------


def test_the_sender_tells_the_channel_what_it_met(client, settings, no_process):
    seen = []
    _chat, mid = seed_queued(client)

    sim = Sim()

    async def main():
        async with Rig(client, settings, sim) as rig:
            rig.attach_errors = [GatewayError("gateway_down")]
            env = rig.env(VirtualClock())
            env.observe = seen.append
            link_ = await Sender(env).send(mid)
            await link_.close()

    asyncio.run(main())
    assert seen == ["gateway_down", None]


def test_the_probe_takes_a_record_without_waiting_for_a_running_check():
    probe = ChannelProbe()
    assert probe._running.acquire(blocking=False)  # a check is running elsewhere
    try:
        probe.record("gateway_inaccessible")
        seen = probe.read(object())
    finally:
        probe._running.release()
    assert (seen.state, seen.code) == ("unavailable", "gateway_inaccessible")
    probe.record("gateway_outdated")
    probe._running.acquire()
    assert probe.read(object()).state == "outdated"
    probe._running.release()
    probe.record(None)
    assert probe._last()[0].state == "ok"
