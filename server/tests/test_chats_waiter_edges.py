"""Edges of the attached wait (plan lot 2 PR 3d, G24): a page of rows with nowhere to go on, and
the hand-over of the connection of the send (`Waiter(env, mid, link=...)`, used by 3d-ii)."""

import asyncio

import pytest
from chats_support import chat_settings, forbid_processes
from worker_support import SID, Rig, Sim, drive, inbound, seed_wait, state

from nexus.chats import waiter
from nexus.chats.link import resume_link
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


def test_rows_without_a_next_cursor_cannot_be_attributed(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim)

    async def no_way_on(ws, frame):
        rows = sim.sessions[SID]
        await Sim._send(ws, frame, result={"rows": rows, "next_cursor": None, "reset": False})
        return True

    sim.hooks["session.transcript"] = no_way_on
    drive(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "foreign_rows") and inbound(client) == 0


# --- a connection handed over by the sender --------------------------------------------------


def handed_over(client, settings, sim, mid, end):
    """Open the link as the sender would, hand it to a `Waiter`, then `end(rig, task)`."""
    async def main():
        async with Rig(client, settings, sim) as rig:
            link = await resume_link(rig.env(), SID)
            task = asyncio.create_task(Waiter(rig.env(), mid, link).run())
            await end(rig, task)
            for _ in range(200):
                if not rig.gateway.live:
                    break
                await asyncio.sleep(0.01)
            rig.open_at_end = len(rig.gateway.live)  # before the server closes the rest
            return rig

    return asyncio.run(main())


def test_a_handed_over_link_is_used_then_detached_and_closed(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim)

    async def finish(_rig, task):
        await asyncio.wait_for(task, 10)

    rig = handed_over(client, settings, sim, mid, finish)
    methods = rig.methods()
    assert methods[:3] == ["runtime.describe", "session.resume", "prompt.receipt"]
    assert len(rig.attaches) == 1 and sim.resumes == 1 and rig.gateway.connections == 1
    assert methods[-1] == "session.detach" and rig.open_at_end == 0
    assert state(client, mid) == ("answered", None)


@pytest.mark.parametrize("how", ["stop", "cancel"])
def test_a_handed_over_link_is_closed_without_detach_on_stop_or_cancel(client, settings, how):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim)

    async def interrupt(rig, task):
        while sim.polls < 2:
            await asyncio.sleep(0.01)
        if how == "stop":
            rig.db.stop()
            await asyncio.wait_for(task, 5)
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    rig = handed_over(client, settings, sim, mid, interrupt)
    assert rig.open_at_end == 0 and "session.detach" not in rig.methods()
    assert len(rig.attaches) == 1 and sim.resumes == 1
    assert state(client, mid) == ("admitted", None)
