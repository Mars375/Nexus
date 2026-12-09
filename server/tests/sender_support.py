"""Support for the sender tests (plan lot 2 PR 3d-ii): a virtual clock and a queued thread."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from chats_support import new_thread, seed_out, thread_id
from sqlalchemy import text
from worker_support import BODY, START, Rig, Sim

from nexus.chats.link import Clock
from nexus.chats.sender import Sender


class VirtualClock(Clock):
    """`sleep` advances both the instant and the monotonic time and records itself: the tests
    never wait for the delays of the sender. Real I/O does not advance it."""

    def __init__(self, at: datetime = START) -> None:
        self.at = at.astimezone(UTC)
        self.mono = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self.at

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)
        self.mono += seconds

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)
        await asyncio.sleep(0)


def seed_queued(client, *, created_at: datetime = START, body: str = BODY,
                sid: str | None = None, cursor: str | None = None,
                profile: str | None = None) -> tuple[str, int]:
    """A thread (with a Hermes session when `sid`) and a `queued` message clicked at
    `created_at`."""
    chat = new_thread(client)
    mid = seed_out(client, chat, "queued", body=body, created_at=created_at, at=created_at)
    if sid is not None or profile is not None:
        with client.app.state.sessionmaker.begin() as session:
            session.execute(text(
                "UPDATE chat_threads SET hermes_session_id = :sid, hermes_profile = :p, "
                "transcript_cursor = :c WHERE id = :id"),
                {"sid": sid, "p": profile, "c": cursor, "id": thread_id(chat)})
    return chat, mid


def run_send(client, settings, sim: Sim, mid: int, clock: VirtualClock, *, scenario=None,
             attach_errors=(), sender: Sender | None = None, **gateway):
    """One `Sender.send`; returns (rig, link). `scenario(rig, sender)` runs before it; a link
    handed back is closed here."""
    async def main():
        async with Rig(client, settings, sim, **gateway) as rig:
            rig.attach_errors = list(attach_errors)
            used = sender or Sender(rig.env(clock))
            if scenario is not None:
                await scenario(rig, used)
            link = await asyncio.wait_for(used.send(mid), 10)
            if link is not None:
                await link.close()
            return rig, link
    return asyncio.run(main())
