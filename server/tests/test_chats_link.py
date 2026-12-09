"""The guarded access of the chat worker to SQLite (plan lot 2 PR 3d, G25): the write in progress
is waited for, and none starts once the worker is stopping."""

import asyncio
import threading

import pytest

from nexus.chats.link import Db, Stopping


class Factory:
    """Counts the sessions it hands out."""

    def __init__(self) -> None:
        self.opened = 0

    def __call__(self):
        self.opened += 1
        return _Session()


class _Session:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_drain_waits_for_the_write_in_progress():
    db = Db(Factory())
    inside, release = threading.Event(), threading.Event()

    def slow(_session):
        inside.set()
        release.wait(5)
        return "done"

    async def main():
        task = asyncio.create_task(db.run(slow))
        await asyncio.to_thread(inside.wait, 5)
        assert not await asyncio.to_thread(db.drain, 0.05)  # still writing
        release.set()
        assert await task == "done"
        assert await asyncio.to_thread(db.drain, 5)

    asyncio.run(main())


def test_no_write_starts_after_stop():
    factory = Factory()
    db = Db(factory)
    db.stop()
    ran = []

    async def main():
        with pytest.raises(Stopping):
            await db.run(lambda _s: ran.append(1))

    asyncio.run(main())
    assert ran == [] and factory.opened == 0


def test_a_write_queued_behind_the_lock_does_not_start_once_stopped():
    # Queued in its thread while another write holds the lock, then `stop`: it never runs.
    db = Db(Factory())
    inside, release = threading.Event(), threading.Event()
    ran = []

    def slow(_session):
        inside.set()
        release.wait(5)

    async def main():
        first = asyncio.create_task(db.run(slow))
        await asyncio.to_thread(inside.wait, 5)
        second = asyncio.create_task(db.run(lambda _s: ran.append(1)))
        await asyncio.sleep(0.05)  # the second thread waits for the lock
        db.stop()
        release.set()
        await first
        with pytest.raises(Stopping):
            await second

    asyncio.run(main())
    assert ran == []
