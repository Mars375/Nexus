"""The bound of a retried message (plan lot 2 PR 4a, H2; cases R9 to R12).

A message retried keeps its `created_at` (the order of the thread, the rate and the audit
depend on it) but its bound starts at the instant of the retry, `submitted_at`, which a `queued`
message holds only then. A `queued` message never retried keeps G21: `created_at`.
"""

from datetime import UTC, datetime, timedelta

import pytest
from chats_support import chat_settings, forbid_processes, raw
from sender_support import VirtualClock, run_send, seed_queued
from worker_support import START, Sim, state

from nexus.chats.gateway_cli import GatewayError
from nexus.clock import TZ

TWO_HOURS = timedelta(hours=2)


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def seed_retried(client, anchor: datetime = START, **kwargs) -> tuple[str, int]:
    """A `queued` message clicked two hours before its retry at `anchor`."""
    chat, mid = seed_queued(client, created_at=anchor - TWO_HOURS, **kwargs)
    raw(client, "UPDATE chat_messages SET submitted_at = :at WHERE id = :id",
        at=anchor.astimezone(TZ).isoformat(), id=mid)
    return chat, mid


def test_a_retried_message_gets_a_new_bound(client, settings):
    clock = VirtualClock()
    _chat, mid = seed_retried(client)
    errors = [GatewayError("gateway_inaccessible")] * 3
    rig, link = run_send(client, settings, Sim(), mid, clock, attach_errors=errors)
    assert link is None and state(client, mid) == ("failed", "gateway_inaccessible")
    assert clock.sleeps == [10.0, 20.0] and len(rig.attaches) == 3  # 0, 10 and 30 s of T
    assert clock.now() - START == timedelta(seconds=30)
    assert rig.gateway.frames == []


def test_a_retried_message_is_sent_once_inside_the_new_bound(client, settings):
    sim, clock = Sim(), VirtualClock()
    _chat, mid = seed_retried(client)
    rig, link = run_send(client, settings, sim, mid, clock)
    assert link is not None and state(client, mid) == ("admitted", None)
    assert [p["submission_id"] for p in sim.submits] == [f"nexus-nx-chatmsg-{mid}"]
    assert rig.methods().count("prompt.submit") == 1


def test_no_attempt_is_planned_past_the_new_bound(client, settings):
    # Retried 45 s ago: the second attempt (10 s) fits, the third (30 s) does not.
    clock = VirtualClock(START + timedelta(seconds=45))
    _chat, mid = seed_retried(client)
    errors = [GatewayError("gateway_down")] * 3
    rig, _link = run_send(client, settings, Sim(), mid, clock, attach_errors=errors)
    assert state(client, mid) == ("failed", "gateway_down")
    assert clock.sleeps == [10.0] and len(rig.attaches) == 2


def test_nothing_is_sent_after_the_new_bound(client, settings):
    clock = VirtualClock(START + timedelta(seconds=61))
    _chat, mid = seed_retried(client)
    sim = Sim()
    rig, link = run_send(client, settings, sim, mid, clock)
    assert link is None and sim.submits == [] and rig.gateway.connections == 0
    assert state(client, mid) == ("failed", "gateway_timeout")


def test_the_anchor_is_compared_as_an_instant_at_the_clock_change(client, settings):
    # 00:59:50Z is 02:59:50+02:00; 30 s later it is 02:00:20+01:00 on the wall: earlier by the
    # clock on the wall, 30 s later by the instants. The bound is in elapsed time.
    anchor = datetime(2026, 10, 25, 0, 59, 50, tzinfo=UTC)
    clock = VirtualClock(anchor + timedelta(seconds=30))
    _chat, mid = seed_retried(client, anchor)
    sim = Sim()
    _rig, link = run_send(client, settings, sim, mid, clock)
    assert link is not None and len(sim.submits) == 1
    late = VirtualClock(anchor + timedelta(seconds=61))
    _chat, other = seed_retried(client, anchor)
    sim = Sim()
    _rig, link = run_send(client, settings, sim, other, late)
    assert link is None and sim.submits == []


def test_a_retry_after_capacity_waits_for_its_own_bound(client, settings):
    clock = VirtualClock()
    _chat, retried = seed_retried(client)  # created two hours ago, retried now
    _chat, starved = seed_queued(client, created_at=START - timedelta(seconds=61))
    results = []

    async def scenario(_rig, sender_):
        results.append(await sender_.expire(retried, no_slot=True))  # not late: nothing written
        results.append(await sender_.expire(starved, no_slot=True))

    run_send(client, settings, Sim(), retried, clock, scenario=scenario)
    assert results == [False, True]
    assert state(client, starved) == ("failed", "chat_capacity")


def test_a_queued_message_never_retried_keeps_created_at(client, settings):
    clock = VirtualClock(START + timedelta(seconds=45))
    _chat, mid = seed_queued(client, created_at=START)
    errors = [GatewayError("gateway_down")] * 3
    rig, _link = run_send(client, settings, Sim(), mid, clock, attach_errors=errors)
    assert state(client, mid) == ("failed", "gateway_down")
    assert clock.sleeps == [10.0] and len(rig.attaches) == 2  # G21 unchanged
