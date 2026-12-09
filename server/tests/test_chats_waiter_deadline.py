"""The deadline of the attached wait (plan lot 2 PR 3d, G24; cases D12): it bounds the whole
wait, the answer included, and no step starts after it. Driven by the injected `FakeClock`,
never by a margin of real time."""

import asyncio
from datetime import timedelta

import pytest
from chats_support import chat_settings, forbid_processes
from worker_support import (
    START,
    FakeClock,
    Rig,
    Sim,
    drive,
    inbound,
    seed_wait,
    state,
)

from nexus.chats import waiter
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.settings import ChatSettings
from nexus.chats.waiter import Waiter


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path, chats=ChatSettings(hermes_gateway=True, reply_max_minutes=1))


@pytest.fixture(autouse=True)
def short_intervals(monkeypatch):
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)
    monkeypatch.setattr(waiter, "RECONNECT_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def advancing(clock, to):
    """A hook that moves the clock (the read took that long), then lets the call go on."""
    async def hook(_ws, _frame):
        clock.at = to
        return False
    return hook


@pytest.mark.parametrize("method", ["prompt.receipt", "session.transcript"])
def test_a_turn_concluded_after_the_deadline_is_not_answered(client, settings, method):
    # The deadline bounds the whole wait: a terminal receipt, or the rows, that come back after
    # `admitted_at + 1 minute` write nothing but `reply_timeout`.
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    sim.hooks[method] = advancing(clock, START + timedelta(minutes=1, microseconds=1))
    drive(client, settings, sim, mid, clock=clock)
    assert state(client, mid) == ("unknown", "reply_timeout") and inbound(client) == 0


@pytest.mark.parametrize("method", ["prompt.receipt", "session.transcript"])
def test_a_turn_concluded_just_before_the_deadline_is_answered(client, settings, method):
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    sim.hooks[method] = advancing(clock, START + timedelta(minutes=1, microseconds=-1))
    drive(client, settings, sim, mid, clock=clock)
    assert state(client, mid) == ("answered", None) and inbound(client) == 1


@pytest.mark.parametrize(("offset", "expected"), [
    (timedelta(minutes=1, microseconds=1), ("unknown", "reply_timeout")),
    (timedelta(minutes=1, microseconds=-1), ("answered", None)),
])
def test_the_deadline_is_checked_under_the_lock_before_the_final_write(
        client, settings, offset, expected):
    # The write waits for the lock of the worker; the deadline passes during that wait.
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)

    async def main():
        async with Rig(client, settings, sim) as rig:
            loop = asyncio.get_running_loop()

            async def hold_the_lock(_ws, _frame):
                if sim.transcripts == 1:  # the empty page: the rows are all read
                    await asyncio.to_thread(rig.db._lock.acquire)

                    def release():
                        clock.at = START + offset  # time passed while the write waited
                        rig.db._lock.release()

                    loop.call_later(0.3, release)
                return False

            sim.hooks["session.transcript"] = hold_the_lock
            await asyncio.wait_for(Waiter(rig.env(clock), mid).run(), 10)

    asyncio.run(main())
    assert state(client, mid) == expected
    assert inbound(client) == (1 if expected[0] == "answered" else 0)


# --- a deadline crossed while idle, or while reconnecting, sends no receipt ----------------


def test_no_receipt_is_sent_when_the_deadline_passes_during_the_idle(client, settings,
                                                                    monkeypatch):
    from nexus.chats.gateway_client import Connection

    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    idle = Connection.idle

    async def slow_idle(self, seconds):
        await idle(self, seconds)
        clock.at = START + timedelta(minutes=1, microseconds=1)  # the wait used the remainder

    monkeypatch.setattr(Connection, "idle", slow_idle)
    drive(client, settings, sim, mid, clock=clock)
    assert sim.polls == 0
    assert state(client, mid) == ("unknown", "reply_timeout") and inbound(client) == 0


def test_no_idle_nor_receipt_after_a_reconnection_that_overran_the_deadline(client, settings,
                                                                          monkeypatch):
    from nexus.chats.gateway_client import Connection

    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    idled = []
    idle = Connection.idle

    async def watching_idle(self, seconds):
        idled.append(seconds)
        await idle(self, seconds)

    monkeypatch.setattr(Connection, "idle", watching_idle)

    async def main():
        async with Rig(client, settings, sim) as rig:
            plain = rig.attach

            def slow_attach(settings_):  # the reconnection takes longer than what was left
                found = plain(settings_)
                clock.at = START + timedelta(minutes=1, microseconds=1)
                return found

            rig.attach = slow_attach
            await asyncio.wait_for(Waiter(rig.env(clock), mid).run(), 10)

    asyncio.run(main())
    assert idled == [] and sim.polls == 0
    assert state(client, mid) == ("unknown", "reply_timeout")


def test_no_sleep_after_a_failed_reconnection_that_overran_the_deadline(client, settings):
    # The reconnection fails, and took longer than what was left: no sleep with the old
    # remainder (up to RECEIPT_SECONDS past the deadline), `reply_timeout` at once.
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    slept = []

    class Spy(FakeClock):
        async def sleep(self, seconds):
            slept.append(seconds)

    clock = Spy(START)

    async def main():
        async with Rig(client, settings, sim) as rig:
            def failing_attach(_settings):
                clock.at = START + timedelta(minutes=1, microseconds=1)
                raise GatewayError("gateway_down")

            rig.attach = failing_attach
            await asyncio.wait_for(Waiter(rig.env(clock), mid).run(), 10)

    asyncio.run(main())
    assert slept == [] and sim.polls == 0
    assert state(client, mid) == ("unknown", "reply_timeout")
