"""The chat worker (plan lot 2 PR 3d-iii, G25 to G27): the task of the lifespan that sends the
`queued` messages and waits for the answers of the `admitted` ones.

Every pass (`POLL_SECONDS`, sleeping first) does two things. It resumes a wait for each
`admitted` message that has none (a restart, G26: reading is not sending, nothing is sent), then
sends the `queued` messages one at a time, by increasing id: one sender, as many waits as slots.
A message is taken only when one of the `CAPACITY` slots (the connections of wait) is free; the
slot is kept from its preparation to the end of its wait. One that finds none is failed
`chat_capacity` once its bound has passed (`Sender.expire`). Writes go through `Db`, in a thread,
under its lock; `attach` blocks, so it runs in a thread outside that lock and is counted here.

`stop` (before the engine is disposed): raises the flag of `Db` (no write starts any more),
cancels the pass and the waits (sockets closed, no `session.detach`; the messages stay as they
are), closes the connection of a wait whose task never started, waits for the `attach` threads
and for the write in progress (`STOP_SECONDS`, then without bound, like `Conversations.stop`).

Gestures that talk to Hermes (`gesture`, PR 4b; `gesture_runner`) are tasks of the worker too,
one at a time for a message and four at most (`hold`, which the abandon of a message takes
as well), cancelled by `stop` like the waits.

A failing message or pass never stops the loop: it is logged by class (G27) and the next one
runs. Logs: references, counts, classes and fixed codes only; never a text, a ticket or an id.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from nexus.chats import gateway_cli, gesture_runner, gestures  # noqa: F401 - registers the bodies
from nexus.chats.capacity import CAPACITY, Attaching, Slots  # noqa: F401 - re-exported
from nexus.chats.link import Clock, Db, Env, Link, Stopping
from nexus.chats.models import ChatMessage
from nexus.chats.sender import Sender
from nexus.chats.waiter import Waiter

log = logging.getLogger("nexus.chats")

POLL_SECONDS = 1.0
STOP_SECONDS = 30.0  # then `stop` goes on waiting, without a bound
RETRY_SECONDS = 30.0  # a wait that failed is not resumed before


def _ids(session: Session, state: str) -> list[int]:
    found = session.scalars(select(ChatMessage.id).where(
        ChatMessage.direction == "out", ChatMessage.state == state).order_by(ChatMessage.id))
    ids = list(found)
    session.rollback()  # a read leaves no snapshot behind
    return ids


def queued_ids(session: Session) -> list[int]:
    return _ids(session, "queued")


def admitted_ids(session: Session) -> list[int]:
    return _ids(session, "admitted")


def _log_failure(error: BaseException) -> None:
    log.error("chat : passe du travailleur échouée (%s)", type(error).__name__)


def _log_gesture_failure(error: BaseException) -> None:
    log.error("chat : geste échoué (%s)", type(error).__name__)


class ChatWorker:
    def __init__(self, factory: sessionmaker[Session], settings, *,
                 attach: Callable | None = None, clock: Clock | None = None,
                 observe: Callable[[str | None], None] | None = None) -> None:
        self.db = Db(factory)
        self.slots = Slots()
        self._attach = attach
        self._attaching = Attaching()
        kwargs = {} if observe is None else {"observe": observe}
        self.env = Env(self.db, settings, self._run_attach, clock or Clock(), **kwargs)
        self.sender = Sender(self.env)
        self._waits: dict[int, asyncio.Task] = {}
        self._owned: dict[int, Link] = {}  # the connection of each wait, until it ends
        # Messages a gesture is about to give a wait: `_resume` opens none for them (H8).
        self._claimed: set[int] = set()
        # The floor of the deadline of a wait a gesture resumed: UTC instants, memory only (H7).
        self.deadlines: dict[int, datetime] = {}
        self._retry_at: dict[int, float] = {}
        self._refused: set[int] = set()  # queued messages that found no free slot
        self._task: asyncio.Task | None = None
        self._stopped = False
        self._gestures: set[asyncio.Task] = set()
        self._held: set[int] = set()  # messages with a gesture (or an abandon) in progress
        self._remote = 0  # the held gestures that talk to Hermes
        self._held_lock = threading.Lock()

    # --- what the sender and the waits call ---------------------------------------------------

    def _run_attach(self, settings):
        """`attach`, in its thread and outside the lock of `Db`; refused once `stop` began."""
        if not self._attaching.enter():
            raise Stopping
        try:
            return (self._attach or gateway_cli.attach)(settings)
        finally:
            self._attaching.leave()

    @property
    def waiting(self) -> set[int]:
        return set(self._waits)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # --- the passes ---------------------------------------------------------------------------

    def start(self) -> None:
        if self._task is None and not self._stopped:
            self._task = asyncio.create_task(self.run())

    async def run(self) -> None:
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                await self.tick()
            except Exception as error:  # noqa: BLE001 - by class only (ADR-006)
                _log_failure(error)

    async def tick(self) -> None:
        if self._stopped:
            return
        try:
            await self._resume()
            await self._send_queued()
        except Stopping:
            return  # the worker is stopping: nothing more is written

    async def join(self) -> None:
        """Wait for the waits in progress (the tests; the loop never does)."""
        while self._waits:
            await asyncio.gather(*self._waits.values(), return_exceptions=True)

    async def _resume(self) -> None:
        """A wait for each `admitted` message that has none, as far as the slots go (G26)."""
        monotonic = self.env.clock.monotonic()
        for message_id in await self.db.run(admitted_ids):
            if (message_id in self._waits or message_id in self._claimed
                    or self._retry_at.get(message_id, 0.0) > monotonic):
                continue
            if not self.slots.take():
                return
            self._spawn(message_id, None)

    async def _send_queued(self) -> None:
        queued = await self.db.run(queued_ids)
        self._refused &= set(queued)  # the ones that left the queue are forgotten
        for message_id in queued:
            if self._stopped:
                return
            try:
                await self._send(message_id)
            except (Stopping, asyncio.CancelledError):
                raise
            except Exception as error:  # noqa: BLE001 - one message never stops the others
                _log_failure(error)
                await self._expire(message_id, no_slot=message_id in self._refused)

    async def _expire(self, message_id: int, *, no_slot: bool = False) -> None:
        """A message that keeps failing is closed once its bound has passed, not left queued."""
        try:
            await self.sender.expire(message_id, no_slot=no_slot)
        except Stopping:
            raise
        except Exception as error:  # noqa: BLE001
            _log_failure(error)

    async def _send(self, message_id: int) -> None:
        # A message that waited for a slot and whose bound has passed fails `chat_capacity` (its
        # cause) even if a slot has just been freed: a send would only end `gateway_timeout`.
        if message_id in self._refused and await self.sender.expire(message_id, no_slot=True):
            self._refused.discard(message_id)
            return
        if not self.slots.take():
            self._refused.add(message_id)
            if await self.sender.expire(message_id, no_slot=True):
                self._refused.discard(message_id)
            return
        self._refused.discard(message_id)
        try:
            link = await self.sender.send(message_id)
        except BaseException:
            self.slots.release()
            raise
        if link is None:
            self.slots.release()
            return
        self._spawn(message_id, link)  # the wait owns the slot and the link from here

    # --- the gestures -------------------------------------------------------------------------

    def _take(self, message_id: int, remote: bool) -> bool:
        with self._held_lock:
            if message_id in self._held or (
                    remote and self._remote >= gesture_runner.GESTURES_MAX):
                return False
            self._held.add(message_id)
            self._remote += remote
            return True

    def _give(self, message_id: int, remote: bool) -> None:
        with self._held_lock:
            self._held.discard(message_id)
            self._remote -= remote

    @contextmanager
    def hold(self, message_id: int, *, remote: bool = True) -> Iterator[bool]:
        """The guard of a message against a second gesture: taken at once or not at all (True
        when taken), usable from a thread. The abandon of a message holds it without counting
        among the gestures to Hermes (`remote=False`): it opens no connection (H14)."""
        taken = self._take(message_id, remote)
        try:
            yield taken
        finally:
            if taken:
                self._give(message_id, remote)

    async def gesture(self, message_id: int, kind: str) -> gesture_runner.Outcome:
        """Run a gesture of `kind` on a message and answer what it validated (`Outcome`), or
        `GestureError`. The guard is taken before anything else and given back when the task
        ends, whoever stopped waiting for it (a closed request does not cancel the gesture)."""
        body = gesture_runner.BODIES[kind]
        if self._stopped:
            raise gesture_runner.stopping()
        if not self._take(message_id, True):
            raise gesture_runner.pending()
        task = asyncio.create_task(gesture_runner.execute(self, message_id, body))
        self._gestures.add(task)
        task.add_done_callback(lambda done: self._gesture_ended(message_id, done))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():  # `stop` cancelled it before its first step
                raise gesture_runner.stopping() from None
            raise

    def _gesture_ended(self, message_id: int, task: asyncio.Task) -> None:
        self._gestures.discard(task)
        self._give(message_id, True)
        if not task.cancelled():
            error = task.exception()  # retrieved: the waiting request (if any) re-raises it
            if error is not None and not isinstance(error, gesture_runner.GestureError):
                _log_gesture_failure(error)

    def claim(self, message_id: int, floor: datetime) -> bool:
        """For a gesture about to resume the wait of a message (H7, H8): a slot and the
        reservation, before the write, so that `_resume` opens no second wait; `floor` is the
        deadline floor of that wait. False when no slot is free; `GestureError` when the message
        already has a wait or a reservation."""
        if message_id in self._waits or message_id in self._claimed:
            raise gesture_runner.pending()
        if not self.slots.take():
            return False
        self._claimed.add(message_id)
        self.deadlines[message_id] = floor
        return True

    def unclaim(self, message_id: int) -> None:
        """The reservation and its slot given back (the write was refused, or failed)."""
        if message_id in self._claimed:
            self._claimed.discard(message_id)
            self.deadlines.pop(message_id, None)
            self.slots.release()

    def adopt(self, message_id: int, link: Link) -> bool:
        """The connection of a gesture becomes the wait of its message: the slot passes to it.
        False once `stop` began (reservation and slot given back; the caller closes the link
        without a `detach`). Synchronous: `stop` sees the wait or the refusal, never between."""
        if message_id not in self._claimed:
            raise ValueError("aucune réservation")
        if self._stopped:
            self.unclaim(message_id)
            return False
        self._claimed.discard(message_id)
        self._spawn(message_id, link)
        return True

    # --- the waits ----------------------------------------------------------------------------

    def _spawn(self, message_id: int, link: Link | None) -> None:
        if link is not None:
            self._owned[message_id] = link
        waiter = Waiter(self.env, message_id, link, self.deadlines.get(message_id))
        task = asyncio.create_task(waiter.run())
        self._waits[message_id] = task
        task.add_done_callback(lambda done: self._ended(message_id, done))

    def _ended(self, message_id: int, task: asyncio.Task) -> None:
        """Also for a task cancelled before its first step: the slot is always given back."""
        self._waits.pop(message_id, None)
        self._owned.pop(message_id, None)
        self.slots.release()
        if not task.cancelled() and task.exception() is not None:
            _log_failure(task.exception())  # the wait is resumed: its floor stays
            self._retry_at[message_id] = self.env.clock.monotonic() + RETRY_SECONDS
        elif not task.cancelled():
            self.deadlines.pop(message_id, None)  # ended for good

    # --- the shutdown -------------------------------------------------------------------------

    async def stop(self) -> None:
        """Before the engine is disposed. Idempotent."""
        if self._stopped:
            return
        self._stopped = True
        self._attaching.close()  # no `attach` starts any more, even one already queued in a thread
        self.db.stop()  # nor any write
        tasks = [t for t in (self._task, *self._waits.values(), *self._gestures)
                 if t is not None]
        owned = list(self._owned.values())
        for task in tasks:
            task.cancel()
        # Shielded: a cancelled `stop` must not cancel the waits a second time, inside their own
        # cleanup (a socket close interrupted there may leave its transport open).
        gathered = asyncio.ensure_future(asyncio.gather(*tasks, return_exceptions=True))
        try:
            try:
                await asyncio.shield(gathered)
            except asyncio.CancelledError:
                while not gathered.done():  # a second cancellation must not reach the tasks
                    try:
                        await asyncio.shield(gathered)
                    except asyncio.CancelledError:
                        continue
                raise
        finally:  # also when `stop` itself is cancelled: nothing stays open, nothing is skipped
            try:
                await self._close_all(owned)
            finally:
                await self._drain()

    async def _close_all(self, links: list[Link]) -> None:
        """The connection of a wait that never started is still open: closed here, each one
        even when the close of the one before failed or `stop` was cancelled in it."""
        if not links:
            return
        first, rest = links[0], links[1:]
        try:
            await first.close()
        except Exception:  # noqa: BLE001, S110 - the others are still to close
            pass
        finally:
            await self._close_all(rest)

    async def _drain(self) -> None:
        waited = gateway_cli.ATTACH_SECONDS + gateway_cli.DRAIN_SECONDS
        if not await asyncio.to_thread(self._attaching.close_and_wait, waited):
            log.warning("chat : appel attach encore en cours à l'arrêt")
        if not await asyncio.to_thread(self.db.drain, STOP_SECONDS):
            log.warning("chat : écriture encore en cours à l'arrêt")
            await asyncio.to_thread(self.db.drain, None)  # the engine is not disposed under it
