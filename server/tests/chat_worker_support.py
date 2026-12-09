"""Support for the tests of `ChatWorker` (plan lot 2 PR 3d-iii): the worker wired to the scripted
Hermes of `worker_support` and to a virtual clock."""

from __future__ import annotations

import asyncio

from sender_support import VirtualClock, open_count, seed_queued
from worker_support import BODY, Rig, Sim, assistant_row, user_row

from nexus.chats import loop as chat_loop


class Harness:
    """`rig` (fake gateway and `attach`) and `worker` (its own `Db`, the rig's `attach`). The
    worker is stopped on exit, whatever the test did."""

    def __init__(self, client, settings, sim: Sim, *, clock: VirtualClock | None = None,
                 observe=None, attach=None, **gateway) -> None:
        self.client, self.settings, self.sim = client, settings, sim
        self.clock = clock or VirtualClock()
        self.observe = observe
        self.attach = attach
        self.rig = Rig(client, settings, sim, **gateway)
        self.worker: chat_loop.ChatWorker | None = None

    async def __aenter__(self) -> Harness:
        await self.rig.__aenter__()
        self.worker = chat_loop.ChatWorker(
            self.client.app.state.sessionmaker, self.settings,
            attach=self.attach or self.rig.attach, clock=self.clock, observe=self.observe)
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            await self.worker.stop()
        finally:
            await self.rig.__aexit__(*exc)

    @property
    def gateway(self):
        return self.rig.gateway

    def methods(self) -> list[str]:
        return self.rig.methods()

    def open_connections(self) -> int:
        return open_count(self.rig.gateway)


async def until(condition, what: str) -> None:
    """Poll a condition of the loop (a real wait that only a failing test ever exhausts)."""
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


def answer_on_submit(sim: Sim, *, reply: str = "réponse", body: str = BODY) -> None:
    """The scripted Hermes writes our user row and a reply into the session of each submit."""
    async def hook(_ws, frame):
        rows = sim.sessions[sim.lives[frame["params"]["session_id"]]]
        rows += [user_row(len(rows) + 1, body), assistant_row(len(rows) + 2, reply)]
        return False
    sim.hooks["prompt.submit"] = hook


def seed_queued_threads(client, count: int, **extra) -> list[int]:
    return [seed_queued(client, **extra)[1] for _ in range(count)]


