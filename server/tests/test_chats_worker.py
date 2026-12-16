"""The chat worker at work (plan lot 2 PR 3d-iii, G25 to G27; cases D1 (received, transcript and
detach), D17 (worker level), D22, D23, D26 and G12 (worker level)), against the scripted Hermes of
`worker_support`. Time is a `VirtualClock`; the sockets are real."""

import asyncio
import logging

import pytest
from chat_worker_support import Harness, answer_on_submit, until
from chats_support import chat_settings, db_bytes, forbid_processes, scalar, secret
from sender_support import VirtualClock, seed_queued
from worker_support import AID, BODY, START, Sim, assistant_row, inbound, seed_wait, state, user_row

from nexus.chats import loop as chat_loop
from nexus.chats import waiter
from nexus.chats.channel import ChannelProbe
from nexus.chats.gateway_cli import GatewayError


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def short_intervals(monkeypatch):
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)
    monkeypatch.setattr(waiter, "RECONNECT_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def run(client, settings, sim, scenario, **options):
    async def main():
        async with Harness(client, settings, sim, **options) as harness:
            await scenario(harness)
            return harness
    return asyncio.run(main())


# --- D1: a message sent by the worker gets its answer ---------------------------------------


def test_a_message_gets_its_answer_and_the_session_is_detached(client, settings):
    sim = Sim()
    answer_on_submit(sim, reply="bonjour Loïc")
    _chat, mid = seed_queued(client)

    async def scenario(h):
        await h.worker.tick()
        assert state(client, mid) == ("admitted", None)  # sent; the wait goes on in a task
        await h.worker.join()

    harness = run(client, settings, sim, scenario)
    assert state(client, mid) == ("answered", None) and inbound(client) == 1
    methods = harness.methods()
    assert methods[:3] == ["runtime.describe", "session.create", "prompt.submit"]
    assert set(methods) == {"runtime.describe", "session.create", "prompt.submit",
                            "prompt.receipt", "session.transcript", "session.detach"}
    assert methods.count("prompt.submit") == 1 and methods[-1] == "session.detach"
    assert harness.gateway.connections == 1  # the wait keeps the connection of the send


def test_the_slot_is_given_back_when_the_wait_ends(client, settings):
    sim = Sim()
    answer_on_submit(sim)
    _chat, mid = seed_queued(client)

    async def scenario(h):
        await h.worker.tick()
        assert h.worker.slots.free == chat_loop.CAPACITY - 1  # held by the wait
        await h.worker.join()
        assert h.worker.slots.free == chat_loop.CAPACITY

    run(client, settings, sim, scenario)
    assert state(client, mid) == ("answered", None)


# --- D17: the first tick resumes every admitted message, sending nothing --------------------


def test_the_first_tick_resumes_every_admitted_message_without_sending(client, settings):
    sim = Sim()
    one = seed_wait(client, sim, at=START, sid="20261208_101500_aaaaaa")[1]
    two = seed_wait(client, sim, at=START, sid="20261208_101500_bbbbbb")[1]

    async def scenario(h):
        await h.worker.tick()
        await h.worker.join()

    harness = run(client, settings, sim, scenario)
    assert state(client, one) == ("answered", None) and state(client, two) == ("answered", None)
    assert inbound(client) == 2
    methods = harness.methods()
    assert "prompt.submit" not in methods and "session.create" not in methods
    assert methods.count("session.resume") == 2


def test_a_message_is_never_waited_on_twice(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim, at=START)

    async def scenario(h):
        await h.worker.tick()
        while sim.polls < 1:
            await asyncio.sleep(0.01)
        await h.worker.tick()  # the wait of the first is still going on
        await h.worker.tick()
        await asyncio.sleep(0.1)  # a second wait, if one had started, would have resumed by now
        assert h.worker.slots.free == chat_loop.CAPACITY - 1
        assert h.worker.waiting == {mid}

    run(client, settings, sim, scenario)
    assert sim.resumes == 1


# --- a wait that fails is logged by class, its slot given back, resumed later ---------------


def test_a_failing_wait_is_logged_by_class_and_resumed_after_a_pause(
        client, settings, monkeypatch, caplog):
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    runs = []

    class Boom(waiter.Waiter):
        async def run(self):
            runs.append(1)
            if len(runs) == 1:
                raise RuntimeError(BODY)  # a text that must never reach the log
            await super().run()

    monkeypatch.setattr(chat_loop, "Waiter", Boom)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        await h.worker.tick()
        await h.worker.join()
        assert runs == [1] and h.worker.slots.free == chat_loop.CAPACITY
        await h.worker.tick()  # too soon: not resumed
        await h.worker.join()
        assert runs == [1]
        h.clock.advance(chat_loop.RETRY_SECONDS + 1)
        await h.worker.tick()
        await h.worker.join()

    run(client, settings, sim, scenario)
    assert runs == [1, 1] and state(client, mid) == ("answered", None)
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
    assert lines == ["chat : passe du travailleur échouée (RuntimeError)"]
    assert not any(BODY in r.getMessage() or BODY in str(r.exc_info) for r in caplog.records)


# --- D26: sends go one at a time, by increasing id ------------------------------------------


def test_sends_go_one_at_a_time_by_increasing_id(client, settings):
    sim = Sim()
    answer_on_submit(sim)
    preparing: list[int] = []  # sessions created whose frame has not arrived yet
    overlaps: list[int] = []

    async def on_create(_ws, _frame):
        overlaps.append(len(preparing))
        preparing.append(1)
        return False

    async def on_submit(ws, frame):
        preparing.pop()
        rows = sim.sessions[sim.lives[frame["params"]["session_id"]]]
        rows += [user_row(len(rows) + 1, BODY), assistant_row(len(rows) + 2, "ok")]
        return False

    sim.hooks["session.create"], sim.hooks["prompt.submit"] = on_create, on_submit
    # The first id has the newest click: only the id orders the sends.
    ids = [seed_queued(client, created_at=START.replace(microsecond=value))[1]
           for value in (900000, 500000, 100000)]

    async def scenario(h):
        await h.worker.tick()
        await h.worker.join()

    run(client, settings, sim, scenario)
    assert [p["submission_id"] for p in sim.submits] == [f"nexus-nx-chatmsg-{i}" for i in ids]
    assert overlaps == [0, 0, 0]


# --- G12 at the level of the worker: the last code met before the frame ---------------------


def test_the_worker_records_the_last_code_before_the_frame_in_the_probe(client, settings):
    probe = ChannelProbe()
    sim = Sim()
    answer_on_submit(sim)
    _chat, mid = seed_queued(client)
    seen = []

    async def scenario(h):
        h.rig.attach_errors = [GatewayError("gateway_down")] * 3
        h.worker.env.observe = lambda code: (seen.append(code), probe.record(code))
        await h.worker.tick()
        assert state(client, mid) == ("failed", "gateway_down")
        state_now = probe._last()[0]
        assert (state_now.state, state_now.code) == ("unavailable", "gateway_down")
        # The gateway is back: the next message opens and the channel is `ok` again.
        _chat2, second = seed_queued(client, created_at=h.clock.now())
        h.rig.attach_errors = []
        await h.worker.tick()
        assert state(client, second)[0] == "admitted"
        assert probe._last()[0].state == "ok"

    run(client, settings, sim, scenario, clock=VirtualClock())
    assert seen[:3] == ["gateway_down"] * 3 and seen[3] is None


def test_the_worker_hands_the_probe_to_its_env(client, settings):
    probe = ChannelProbe()
    worker = chat_loop.ChatWorker(client.app.state.sessionmaker, settings, observe=probe.record)
    assert worker.env.observe == probe.record


# --- D23: a failing pass is logged by class and the loop goes on -----------------------------


def test_a_failing_pass_is_logged_by_class_and_the_next_one_runs(
        client, settings, monkeypatch, caplog):
    sim = Sim()
    answer_on_submit(sim)
    _chat, mid = seed_queued(client)
    real, calls = chat_loop.queued_ids, []

    def flaky(session):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError(BODY)  # a text that must never reach the log
        return real(session)

    monkeypatch.setattr(chat_loop, "queued_ids", flaky)
    monkeypatch.setattr(chat_loop, "POLL_SECONDS", 0.01)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        h.worker.start()
        # The terminal state, not « no longer queued »: `admitted` comes first, and `join()`
        # returns at once while the wait of that message is not registered yet (a too early stop).
        await until(lambda: state(client, mid)[0] == "answered", "the message was never answered")
        await h.worker.join()

    run(client, settings, sim, scenario)
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
    assert lines.count("chat : passe du travailleur échouée (RuntimeError)") == 1
    assert not any(BODY in r.getMessage() or BODY in str(r.exc_info) for r in caplog.records)
    assert state(client, mid) == ("answered", None)


def test_one_failing_message_does_not_stop_the_others(client, settings, monkeypatch, caplog):
    sim = Sim()
    answer_on_submit(sim)
    first = seed_queued(client)[1]
    second = seed_queued(client)[1]
    real = chat_loop.Sender.send

    async def send(self, message_id):
        if message_id == first:
            raise ValueError(BODY)
        return await real(self, message_id)

    monkeypatch.setattr(chat_loop.Sender, "send", send)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        await h.worker.tick()
        await h.worker.join()
        assert state(client, first) == ("queued", None)  # its bound has not passed
        h.clock.advance(61)  # past the bound: the failing message is closed, not left forever
        await h.worker.tick()
        assert h.worker.slots.free == chat_loop.CAPACITY  # a send that raised kept no slot

    run(client, settings, sim, scenario)
    assert state(client, second) == ("answered", None)
    assert state(client, first) == ("failed", "gateway_timeout")
    assert not any(BODY in r.getMessage() for r in caplog.records)
    assert sum("passe du travailleur échouée (ValueError)" in r.getMessage()
               for r in caplog.records) == 2  # one per pass


# --- D22: nothing secret is stored or logged --------------------------------------------------


def test_ticket_and_reply_secrets_are_never_stored_nor_logged(client, settings, caplog):
    sim = Sim()
    leaked = secret()
    answer_on_submit(sim, reply=f"voici {leaked} et le reste")
    chat, mid = seed_queued(client)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        await h.worker.tick()
        await h.worker.join()

    harness = run(client, settings, sim, scenario)
    assert state(client, mid) == ("answered", None)
    ticket = harness.rig.ticket.encode()
    stored = db_bytes(settings)
    assert ticket not in stored and leaked.encode() not in stored
    assert scalar(client, "SELECT redacted FROM chat_messages WHERE direction = 'in'") == 1
    shown = client.get(f"/api/chats/{chat}/messages")
    assert shown.status_code == 200
    assert leaked not in shown.text and harness.rig.ticket not in shown.text
    logged = "\n".join(r.getMessage() + str(r.exc_info) + str(r.args) for r in caplog.records)
    assert harness.rig.ticket not in logged and leaked not in logged and BODY not in logged


def test_a_failed_open_never_logs_the_ticket(client, settings, caplog):
    sim = Sim()
    _chat, mid = seed_queued(client)
    caplog.set_level(logging.DEBUG)

    async def scenario(h):
        h.rig.attach_errors = [GatewayError("gateway_down")] * 3
        await h.worker.tick()

    harness = run(client, settings, sim, scenario)
    assert state(client, mid) == ("failed", "gateway_down")
    assert harness.rig.ticket not in "\n".join(r.getMessage() for r in caplog.records)
    assert AID not in "\n".join(r.getMessage() for r in caplog.records)
