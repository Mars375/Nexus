"""Plumbing shared by the senders and the waiters of the chat worker (plan lot 2 PR 3d, G24,
G25): the clock, the guarded access to SQLite and one connection to the gateway.

Every write of the worker runs in a thread, under one `threading.Lock`, and starts only when
the worker is not stopping: `Db.drain` is how `ChatWorker.stop` waits for the write in progress
before the engine is disposed (a task cancelled on the event loop does not stop its thread).
Nothing received is logged here; every failure is a `GatewayError` with a fixed code.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TypeVar

from sqlalchemy.orm import Session, sessionmaker

from nexus.chats import gateway_shapes as shapes
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gateway_client import Connection, RpcRefused, connect
from nexus.clock import now as paris_now
from nexus.conversations import refs

log = logging.getLogger("nexus.chats")

T = TypeVar("T")


class Stopping(Exception):
    """The worker is stopping: no new write starts."""


class Expired(Exception):
    """The caller's bound passed between two steps: no new exchange starts."""


class Clock:
    """Instants in UTC (deadlines are persistent instants, compared as such), durations on the
    monotonic clock; the tests replace it."""

    def now(self) -> datetime:
        return paris_now().astimezone(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class Db:
    """One session per call, in a thread, under the worker's lock."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory
        self._lock = threading.Lock()
        self._stopping = threading.Event()

    async def run(self, work: Callable[[Session], T]) -> T:
        return await asyncio.to_thread(self._call, work)

    def _call(self, work: Callable[[Session], T]) -> T:
        with self._lock:
            if self._stopping.is_set():  # checked under the lock, like `Conversations.tick`
                raise Stopping
            with self._factory() as session:
                return work(session)

    def stop(self) -> None:
        self._stopping.set()

    def drain(self, timeout: float | None) -> bool:
        """Wait for the write in progress; False if it outlived `timeout` (None: no limit)."""
        if not self._lock.acquire(timeout=-1 if timeout is None else timeout):
            return False
        self._lock.release()
        return True


def _ignore(_code: str | None) -> None:
    return None


@dataclass
class Env:
    """What a sender or a waiter needs: `attach(settings)` runs the CLI (blocking, so in a
    thread, never under the SQLite lock). `observe(code)` tells the channel state what the
    opening of a connection met (None: it worked); it never blocks."""

    db: Db
    settings: object
    attach: Callable
    clock: Clock
    observe: Callable[[str | None], None] = _ignore


_NOTED = frozenset({"failed", "failed_after_submit", "unknown"})


def note_state(message_id: int, state: str | None, code: str | None) -> None:
    """The fixed log line of a message that ended `failed` or `unknown` (G27)."""
    if state in _NOTED:
        log.info("chat : %s → %s (%s)", refs.chat_message_ref(message_id), state, code)


@dataclass
class Link:
    """One open connection and, once attached to a session, its live ids (memory only)."""

    conn: Connection
    described: shapes.Described
    opened: shapes.Opened | None = None

    async def close(self) -> None:
        """Bounded by the close timeout of the socket; a cancellation (the worker stops) waits for
        it: interrupted, websockets would leave the transport open instead of aborting it."""
        task = asyncio.ensure_future(self.conn.close())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.cancelled():
                    raise
                cancelled = True
            except Exception:  # noqa: BLE001, S110 - read below, once the close is over
                pass
        if cancelled:
            task.exception()  # retrieved: the cancellation goes on first
            raise asyncio.CancelledError
        task.result()


async def open_link(env: Env, expired: Callable[[], bool] | None = None) -> Link:
    """`attach`, connection and `runtime.describe`: `GatewayError` with a fixed code otherwise.
    `expired()` is asked after `attach` and after the connection: when true, the next step does
    not start (`Expired`, the socket closed)."""
    attach = await asyncio.to_thread(env.attach, env.settings)
    if expired is not None and expired():
        raise Expired
    conn = await connect(attach)
    if expired is not None and expired():
        await conn.close()
        raise Expired
    described, refused = None, False
    try:
        described = await shapes.describe(conn, attach.profile_id)
    except RpcRefused:
        refused = True
    except BaseException:
        await conn.close()
        raise
    if refused:
        await conn.close()
        raise GatewayError("gateway_down")
    return Link(conn, described)


async def resume_link(env: Env, stored_id: str) -> Link:
    """A new connection attached to the session `stored_id` (`session.resume`, no history)."""
    link = await open_link(env)
    try:
        link.opened = await shapes.resume(link.conn, stored_id)
    except BaseException:
        await link.close()
        raise
    return link
