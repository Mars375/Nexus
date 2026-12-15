"""What every gesture of the chat that talks to Hermes shares (plan lot 2 PR 4b, H8, H14).

A gesture is a task of the worker, one at a time for a message (`ChatWorker.hold`) and four at
most (`GESTURES_MAX`), whose body (`BODIES[kind]`, a coroutine taking a `Run`) only decides: the
`Run` opens the connection, bounds the exchanges, writes and cleans up.

- The exchanges with Hermes share one bound of `GESTURE_SECONDS` (`Run.exchange`); the writes
  are not under it: once the rows are read the write goes to its end, so the answer never says
  "not done" about a change that is committed.
- Every write runs shielded (`Run.write`): a cancellation (the worker stops) waits for it, and
  the state it validated is what the gesture answers.
- The answer is always an `Outcome`, or a `GestureError` when nothing was validated and no frame
  with effect (`Run.effect`) left. A cut, the bound or the stop after such a frame, or after a
  commit, answers with the state known (202), never 503.
- The answer is computed before the cleanup; the connection is detached then closed (closed only
  when cancelled), whatever happened.

Fixed words only: no reason, id, ticket or value received is ever in an error or a log.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from nexus.chats import gateway_shapes as shapes
from nexus.chats.gateway_cli import BEFORE_FRAME, GatewayError
from nexus.chats.gateway_client import RpcRefused
from nexus.chats.link import Link, Stopping, open_link

if TYPE_CHECKING:
    from nexus.chats.loop import ChatWorker

GESTURES_MAX = 4  # gestures to Hermes in flight, all of Nexus
GESTURE_SECONDS = 45.0  # the exchanges of one gesture, together

log = logging.getLogger("nexus.chats")

WORDS = {
    "hermes_bin_missing": "Hermes est introuvable : geste non fait",
    "gateway_down": "passerelle Hermes injoignable : geste non fait",
    "gateway_timeout": "passerelle Hermes trop lente : geste non fait",
    "gateway_incompatible": "passerelle Hermes incompatible : geste non fait",
    "gateway_profile": "profil Hermes inattendu : geste non fait",
    "gateway_draining": "passerelle Hermes en arrêt : geste non fait",
    "gateway_inaccessible": "passerelle Hermes inaccessible : geste non fait",
    "gateway_not_local": "passerelle Hermes non locale : geste non fait",
    "gateway_outdated": "passerelle Hermes trop ancienne : geste non fait",
    "gateway_protocol": "réponse inattendue de la passerelle Hermes : geste non fait",
    "gateway_session_id": "session Hermes introuvable : geste non fait",
    "gateway_transcript": "historique Hermes illisible : geste non fait",
    "gateway_refused": "la passerelle Hermes a refusé : geste non fait",
}
assert set(WORDS) == BEFORE_FRAME | {"gateway_refused"}


@dataclass(frozen=True)
class Outcome:
    """What a gesture answers: the state and code of the message. `status` 202: a frame with
    effect or a commit may not be visible whole, the state is the one known. `wrote`: this
    gesture changed the message (the log line, the idempotent answers do not). `asked`: a stop
    was sent to Hermes without the message changing (the log line of that gesture)."""

    state: str
    code: str | None
    status: int = 200
    wrote: bool = False
    asked: bool = False


class GestureError(Exception):
    """A gesture that did nothing durable: its HTTP status, fixed code and fixed words."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


def pending() -> GestureError:
    return GestureError(409, "gesture_pending",
                        "message : un geste est déjà en cours ; réessaie dans un instant")


def stopping() -> GestureError:
    return GestureError(503, "chat_stopping", "Nexus s'arrête : geste non fait")


class Accepted(Exception):
    """A cut, the bound or a refusal after a frame with effect: the answer is the known state."""


@dataclass
class Progress:
    done: Outcome | None = None  # a change this gesture committed
    known: Outcome | None = None  # the state known when a frame with effect left
    confirmed: bool = False  # the frame with effect came back: later refusals are not its own
    asked: bool = False  # a stop was accepted by Hermes: kept by every 202 exit (the log line)


Body = Callable[["Run"], Awaitable[Outcome]]
BODIES: dict[str, Body] = {}


class Run:
    def __init__(self, worker: ChatWorker, message_id: int) -> None:
        self.worker, self.env, self.message_id = worker, worker.env, message_id
        self.link: Link | None = None
        self.progress = Progress()
        self.cancelled = False
        self._deadline = asyncio.get_running_loop().time() + GESTURE_SECONDS

    @asynccontextmanager
    async def exchange(self):
        """The calls to Hermes: the shared bound, the errors of the gateway turned into fixed
        answers. After a commit, or a frame with effect, a cut or the bound is `Accepted` (the
        commit first); a refusal is too once the frame with effect came back (`confirm`), never
        before: a refused frame did nothing."""
        if asyncio.get_running_loop().time() >= self._deadline:
            self._fail("gateway_timeout")  # the cut would only come at the next turn of the loop
        failed = None
        try:
            async with asyncio.timeout_at(self._deadline):
                yield
        except GatewayError as error:
            failed = error.code
        except RpcRefused:
            failed = "gateway_refused"
        except TimeoutError:
            failed = "gateway_timeout"
        if failed is not None:
            self._fail(failed)

    def within(self) -> bool:
        """Whether the bound of the exchanges is not reached yet (asked before each frame)."""
        return asyncio.get_running_loop().time() < self._deadline

    def _fail(self, failed: str) -> None:
        progress = self.progress
        if progress.done is not None or (progress.known is not None and (
                failed != "gateway_refused" or progress.confirmed)):
            raise Accepted  # never inside an `except`: no received value in its context
        raise GestureError(503, failed, WORDS[failed])

    async def open(self, stored_id: str) -> Link:
        """A connection attached to the session (`session.resume`, no history); kept by the run
        until `handoff`."""
        async with self.exchange():
            link = await self._connect()
            try:
                link.opened = await shapes.resume(link.conn, stored_id)
            except BaseException:
                await link.close()  # a refused resume is not a failure of the opening
                raise
            self.link = link
        return link

    async def _connect(self) -> Link:
        """The opening only (`attach`, connection, `describe`): its issue goes to the state of
        the channel, like the sender's (spec §4.8); a later refusal does not."""
        try:
            link = await open_link(self.env)
        except GatewayError as error:
            self.env.observe(error.code)
            raise
        self.env.observe(None)
        return link

    def effect(self, known: Outcome) -> None:
        """Called right before a frame with effect: from here a cut is a 202 with `known`."""
        self.progress.known = known

    def confirm(self) -> None:
        """The frame with effect came back: a refusal of a later call says nothing of it."""
        self.progress.confirmed = True

    async def write(self, work: Callable, record: Callable[[object], Outcome | None]
                    | None = None):
        """`work(session)` in a thread under the lock of `Db`, shielded: a cancellation waits for
        its end, then `record(result)` says what it validated and the cancellation goes on."""
        task = asyncio.ensure_future(self.env.db.run(work))
        cancelled = False
        while True:
            try:
                result = await asyncio.shield(task)
                break
            except asyncio.CancelledError:
                if task.cancelled():
                    raise
                cancelled = self.cancelled = True  # the thread goes on: wait for what it did
            except Exception as error:
                if not cancelled or not (self.progress.done or self.progress.known):
                    raise
                # Stopping: the answer is what is known, the failure stays in the log.
                if not isinstance(error, Stopping):
                    log.error("chat : écriture de geste échouée à l'arrêt (%s)",
                              type(error).__name__)
                raise asyncio.CancelledError from None
        outcome = record(result) if record is not None else None
        if outcome is not None:  # a write that records nothing keeps what an earlier one did
            self.progress.done = outcome
        if cancelled:
            raise asyncio.CancelledError
        return result

    def handoff(self) -> Link:
        """The connection leaves the run (a wait takes it): it is no longer cleaned up here."""
        link, self.link = self.link, None
        if link is None:
            raise ValueError("aucune connexion à remettre")
        return link

    def stopped(self) -> Outcome:
        """The answer when the worker stops: the committed state, else the known one (202)."""
        if self.progress.done is not None:
            return self.progress.done
        if self.progress.known is not None:
            return replace(self.progress.known, status=202, wrote=False,
                           asked=self.progress.asked)
        raise stopping()

    def accepted(self) -> Outcome:
        """A cut or the bound after a commit or a frame with effect: the commit, else the known
        state (202)."""
        if self.progress.done is not None:
            return self.progress.done
        return replace(self.progress.known, status=202, wrote=False, asked=self.progress.asked)

    async def release(self) -> None:
        """Detach (unless cancelled) then close: the socket is always closed."""
        link, self.link = self.link, None
        if link is None:
            return
        try:
            late = asyncio.get_running_loop().time() >= self._deadline
            if not (self.cancelled or late) and link.opened is not None:
                try:  # only within the bound, and no longer than what is left of it
                    async with asyncio.timeout_at(self._deadline):
                        await shapes.detach(link.conn, link.opened.live_id,
                                            link.opened.subscription_id)
                except (GatewayError, RpcRefused, TimeoutError):
                    pass
        finally:
            await link.close()


async def execute(worker: ChatWorker, message_id: int, body: Body) -> Outcome:
    """The gesture as a task of the worker: the answer first, the cleanup after."""
    run = Run(worker, message_id)
    result: Outcome | None = None
    error: BaseException | None = None
    try:
        result = await body(run)
    except (Stopping, asyncio.CancelledError):
        run.cancelled = True
        try:
            result = run.stopped()
        except GestureError as refused:
            error = refused
    except Accepted:
        result = run.accepted()
    except BaseException as caught:  # noqa: BLE001 - re-raised below, after the cleanup
        error = caught
        progress = run.progress
        if isinstance(caught, Exception) and (
                progress.done is not None or (progress.known is not None and progress.confirmed)):
            # A committed change, or a frame with effect that came back, is never answered with
            # a failure: the commit, else the known state (202), is the answer.
            if not isinstance(caught, GestureError):
                log.error("chat : geste échoué (%s)", type(caught).__name__)
            result, error = run.accepted(), None
    try:
        await run.release()
    except (Exception, asyncio.CancelledError):  # noqa: BLE001, S110 - the answer is computed
        pass
    if isinstance(error, GestureError):
        error.__context__ = error.__cause__ = None  # the gateway error that led here stays there
    if error is not None:
        raise error
    return result
