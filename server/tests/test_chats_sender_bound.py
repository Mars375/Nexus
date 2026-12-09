"""The bound and the last code of the sender after review (plan lot 2 PR 3d-ii, G21): the
frame never leaves after `created_at + 60 s` (also when `take` came back late), no exchange
starts past it, and `last_code` is the last transient code seen, cleared by a working open."""

import asyncio
from datetime import timedelta

import pytest
from chats_support import chat_settings, forbid_processes, scalar
from sender_support import VirtualClock, open_count, run_send, seed_queued
from worker_support import SID, START, Rig, Sim, state

from nexus.chats import link
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.link import Db, Expired, open_link
from nexus.chats.sender import Sender


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


# --- the frame never leaves after the bound, take included ---------------------------------


def late_after_take(monkeypatch, clock, seconds=61):
    original = Db._call

    def call(self, work):
        if getattr(work, "__name__", "") != "_take":
            return original(self, work)
        result = original(self, work)
        clock.advance(seconds)  # the lock wait and the scheduling carried it past the bound
        return result

    monkeypatch.setattr(Db, "_call", call)


def test_a_take_that_comes_back_late_sends_no_frame(client, settings, monkeypatch):
    clock, sim = VirtualClock(), Sim()
    late_after_take(monkeypatch, clock)
    _chat, mid = seed_queued(client)
    rig, link_ = run_send(client, settings, sim, mid, clock)
    assert link_ is None and sim.submits == [] and "prompt.submit" not in rig.methods()
    assert state(client, mid) == ("failed", "gateway_timeout")
    assert scalar(client, "SELECT settled_at IS NOT NULL FROM chat_messages WHERE id = :i",
                  i=mid) == 1
    assert rig.open_at_return == 0 and "session.detach" not in rig.methods()


def test_a_take_inside_the_bound_still_sends(client, settings, monkeypatch):
    clock, sim = VirtualClock(), Sim()
    late_after_take(monkeypatch, clock, seconds=59)
    _chat, mid = seed_queued(client)
    _rig, link_ = run_send(client, settings, sim, mid, clock)
    assert link_ is not None and len(sim.submits) == 1
    assert state(client, mid) == ("admitted", None)


# --- no exchange starts past the bound ------------------------------------------------------


def test_nothing_is_connected_after_an_attach_that_overran(client, settings):
    clock = VirtualClock()
    _chat, mid = seed_queued(client)
    rig, link_ = run_send(client, settings, Sim(), mid, clock,
                          attach_errors=[lambda: clock.advance(61)])
    assert link_ is None and rig.gateway.connections == 0
    assert state(client, mid) == ("failed", "gateway_timeout")


def test_no_transcript_read_starts_after_a_resume_that_overran(client, settings):
    clock, sim = VirtualClock(), Sim()
    sim.sessions[SID] = []

    async def slow(ws, frame):
        clock.advance(61)
        await sim._send(ws, frame, result={"session_id": "live-1", "subscription_id": "s",
                                           "stored_session_id": SID})
        return True

    sim.hooks["session.resume"] = slow
    _chat, mid = seed_queued(client, sid=SID, profile="default")
    rig, link_ = run_send(client, settings, sim, mid, clock)
    assert link_ is None and "session.transcript" not in rig.methods()
    assert state(client, mid) == ("failed", "gateway_timeout") and rig.open_at_return == 0


def test_open_link_stops_between_its_steps_when_expired(client, settings):
    sim, calls = Sim(), []

    def expired():
        calls.append(1)
        return len(calls) >= 2  # fine after `attach`, expired after the connection

    async def main():
        async with Rig(client, settings, sim) as rig:
            with pytest.raises(Expired) as caught:
                await open_link(rig.env(VirtualClock()), expired)
            await asyncio.sleep(0.1)
            rig.open_at_return = open_count(rig.gateway)
            return rig, caught.value

    rig, error = asyncio.run(main())
    assert "runtime.describe" not in rig.methods() and rig.open_at_return == 0
    assert error.__context__ is None and rig.ticket not in repr(error)
    assert link.Expired is Expired


# --- last_code ------------------------------------------------------------------------------


def two(client, settings, scenario_work, **kwargs):
    """Run `scenario_work(rig, sender)` with one sender; returns it."""
    holder = []

    async def scenario(rig, sender_):
        holder.append(sender_)
        await scenario_work(rig, sender_)

    _chat, other = seed_queued(client)
    run_send(client, settings, Sim(), other, VirtualClock(), scenario=scenario, **kwargs)
    return holder[0]


def test_a_working_open_clears_a_stale_code(client, settings):
    _chat, first = seed_queued(client)
    _chat, behind = seed_queued(client, created_at=START - timedelta(seconds=61))

    async def work(_rig, sender_):
        sender_.last_code = "gateway_down"  # an old outage
        link_ = await sender_.send(first)  # the gateway works now
        await link_.close()
        await sender_.expire(behind)

    two(client, settings, work)
    assert state(client, behind) == ("failed", "gateway_timeout")


def test_a_transient_code_after_the_open_is_kept_for_the_next(client, settings):
    sim = Sim()
    sim.sessions[SID] = [{"row_kind": "message"}]
    _chat, first = seed_queued(client, sid=SID, profile="default")
    _chat, behind = seed_queued(client, created_at=START - timedelta(seconds=61))

    async def refuse(ws, frame):
        await sim._send(ws, frame, error={"code": -32000, "message": "x",
                                          "data": {"reason": "queue_full"}})
        return True

    sim.hooks["session.transcript"] = refuse

    async def main():
        async with Rig(client, settings, sim) as rig:
            sender_ = Sender(rig.env(VirtualClock()))
            await sender_.send(first)
            await sender_.expire(behind)

    asyncio.run(main())
    assert state(client, first) == ("failed", "gateway_transcript")
    assert state(client, behind) == ("failed", "gateway_transcript")


def test_a_permanent_code_never_becomes_the_last_code(client, settings):
    sim = Sim()
    sim.refuse["session.resume"] = "not_found"
    _chat, first = seed_queued(client, sid=SID, profile="default")
    _chat, behind = seed_queued(client, created_at=START - timedelta(seconds=61))

    async def main():
        async with Rig(client, settings, sim) as rig:
            sender_ = Sender(rig.env(VirtualClock()))
            await sender_.send(first)
            await sender_.expire(behind)
            return sender_

    sender_ = asyncio.run(main())
    assert state(client, first) == ("failed", "gateway_session_id")
    assert sender_.last_code is None
    assert state(client, behind) == ("failed", "gateway_timeout")


def test_an_open_failure_is_cached_as_the_last_code_and_observed(client, settings):
    seen = []

    async def main():
        async with Rig(client, settings, Sim()) as rig:
            rig.attach_errors = [GatewayError("gateway_down")] * 3
            env = rig.env(VirtualClock())
            env.observe = seen.append
            sender_ = Sender(env)
            await sender_.send(mid)
            return sender_

    _chat, mid = seed_queued(client)
    sender_ = asyncio.run(main())
    assert sender_.last_code == "gateway_down" and seen == ["gateway_down"] * 3
