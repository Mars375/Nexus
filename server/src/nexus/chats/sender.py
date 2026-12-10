"""The send of one queued chat message (plan lot 2 PR 3d, G20 to G23; spec §4.5).

Preparation is done with the message still `queued`: profile check, `attach`, connection,
`runtime.describe`, `session.create` or `session.resume`, start cursor. Then `turns.take` (one
transaction: `queued → submitting` and the cursor, session and profile of the thread), and only
then the `prompt.submit` frame. A stop before `take` leaves a `queued` message (nothing left);
a stop after it leaves `submitting` (a frame may have left: `unknown` at the next start).

Bound (G21): the instant of the click, `created_at`, plus `BOUND_SECONDS`; for a message retried
(PR 4a, H2) the instant of the retry, `submitted_at` (a `queued` message holds one only
then). No attempt starts after it and the bound is read again after every await and, last,
under the database lock right before `take`: the frame never leaves after it. Attempts start at
0, 10 and 30 s of the first (`RETRY_DELAYS`); a permanent code is not retried; the message
fails as soon as no attempt can start any more, with the code of the last attempt. A
message whose bound passed before its first attempt takes the last code the sender met, else
`gateway_timeout`, or `chat_capacity` when no connection was free (`expire`).

After the frame nothing is ever sent again (G18): a lost answer, an answer with no usable
admission or any refusal ends `unknown`. A shutdown (`Stopping`, cancellation) writes nothing
and closes the socket without `session.detach`; early exits before the frame close it too.
Logs: references and fixed codes only (G27).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.chats import gateway_shapes as shapes
from nexus.chats import turns
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gateway_client import RpcRefused
from nexus.chats.link import Env, Expired, Link, Stopping, note_state, open_link
from nexus.chats.models import ChatMessage, ChatThread
from nexus.chats.transitions import PERMANENT, PRE_ADMISSION_REFUSALS
from nexus.conversations import refs

log = logging.getLogger("nexus.chats")

BOUND_SECONDS = 60.0
RETRY_DELAYS = (0.0, 10.0, 30.0)
PAGES_MAX = 100
PROFILE = "default"  # the only profile served (G5)


class _Late(Exception):
    """The bound passed: no frame may leave."""


@dataclass(frozen=True)
class Queued:
    state: str
    created_at: datetime
    submitted_at: datetime | None
    body: str
    thread_id: int
    stored_id: str | None
    profile: str | None
    cursor: str | None

    @property
    def anchor(self) -> datetime:
        """Where the bound starts: the retry of the message, else its click (H2)."""
        return self.submitted_at or self.created_at


def read_queued(session: Session, message_id: int) -> Queued | None:
    row = session.execute(
        select(ChatMessage.state, ChatMessage.created_at, ChatMessage.submitted_at,
               ChatMessage.body, ChatMessage.thread_id, ChatThread.hermes_session_id,
               ChatThread.hermes_profile, ChatThread.transcript_cursor)
        .join(ChatThread, ChatThread.id == ChatMessage.thread_id)
        .where(ChatMessage.id == message_id, ChatMessage.direction == "out")).first()
    session.rollback()  # a read leaves no snapshot behind
    return None if row is None else Queued(*row)


class Sender:
    """One send at a time (the worker calls `send` serially). `last_code` is the last code the
    opening of a connection met, for the messages that expire behind it."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.last_code: str | None = None

    def _left(self, anchor: datetime) -> float:
        """Seconds to the bound, from the persistent instant (UTC, never wall-clock time)."""
        bound = anchor.astimezone(UTC) + timedelta(seconds=BOUND_SECONDS)
        return (bound - self.env.clock.now()).total_seconds()

    async def send(self, message_id: int) -> Link | None:
        """The link, attached to the session, of a message now `admitted` (the caller owns it);
        None when it ended otherwise (failed, unknown, gone) or the task stopped."""
        env, clock = self.env, self.env.clock
        first: float | None = None
        code: str | None = None
        anchor: datetime | None = None
        for index, delay in enumerate(RETRY_DELAYS):
            if index:
                wait = max(0.0, first + delay - clock.monotonic())
                if wait >= self._left(anchor):
                    break  # no attempt can start before the bound: fail now
                await clock.sleep(wait)
            row = await env.db.run(lambda s: read_queued(s, message_id))
            if row is None or row.state != "queued":
                return None  # deleted, or a gesture came first
            anchor = row.anchor
            if row.profile not in (None, PROFILE):  # before any connection
                await self._fail(message_id, "profile_changed")
                return None
            if self._left(anchor) <= 0:
                break
            if first is None:
                first = clock.monotonic()
            try:
                return await self._attempt(message_id, row)
            except _Late:
                break
            except GatewayError as error:
                code = error.code
                if code in PERMANENT:
                    break
                self.last_code = code  # the last transient code seen (G21), for those behind
        await self._fail(message_id, code or self.last_code or "gateway_timeout")
        return None

    async def expire(self, message_id: int, *, no_slot: bool = False) -> bool:
        """Fail a `queued` message whose bound passed before any attempt (it waited behind
        another send, or for a free connection); the bound is read under the lock."""
        code = "chat_capacity" if no_slot else (self.last_code or "gateway_timeout")

        def write(session: Session) -> bool:
            row = read_queued(session, message_id)
            if row is None or row.state != "queued" or self._left(row.anchor) > 0:
                return False
            return turns.fail_queued(session, message_id, code)

        done = await self.env.db.run(write)
        if done:
            note_state(message_id, "failed", code)
        return done

    async def _fail(self, message_id: int, code: str) -> None:
        done = await self.env.db.run(lambda s: turns.fail_queued(s, message_id, code))
        if done:
            note_state(message_id, "failed", code)

    async def _attempt(self, message_id: int, row: Queued) -> Link | None:
        """One attempt; the link is closed unless handed over (also when cancelled)."""
        link: Link | None = None
        handed = False
        try:
            link = await self._open(row)
            self._check(row)  # `link` is set: the `finally` closes it
            cursor = await self._session(link, row)
            self._check(row)
            stored = link.opened.stored_id

            def _take(session: Session):
                # The last look at the bound, under the lock: waiting for it may have been long.
                if self._left(row.anchor) <= 0:
                    return None
                return turns.take(session, message_id, cursor=cursor, session_id=stored,
                                  profile=PROFILE)

            taken = await self.env.db.run(_take)
            if taken is None:
                raise _Late
            if taken.state != "submitting":
                note_state(message_id, taken.state, taken.code)
                return None  # gone, or failed on the thread (session or profile)
            if self._left(row.anchor) <= 0:
                # `take` came back late: the frame never leaves after the bound. Nothing was
                # sent, so this is a failure of before the frame (`submitting → failed`).
                code = self.last_code or "gateway_timeout"
                if await self.env.db.run(lambda s: turns.after_frame(
                        s, message_id, "failed", code)):
                    note_state(message_id, "failed", code)
                return None
            if await self._frame(message_id, link, row.body):
                handed = True
                return link
            return None
        finally:
            if link is not None and not handed:
                await link.close()  # no `detach`: only the socket

    def _check(self, row: Queued) -> None:
        if self._left(row.anchor) <= 0:
            raise _Late

    async def _open(self, row: Queued) -> Link:
        env = self.env
        try:
            link = await open_link(env, lambda: self._left(row.anchor) <= 0)
        except Expired:
            raise _Late from None
        except GatewayError as error:
            env.observe(error.code)  # the open step only (the state of the channel)
            raise
        env.observe(None)
        self.last_code = None  # a working open ends the outage this code told of
        return link

    async def _session(self, link: Link, row: Queued) -> str | None:
        """Create or resume the session; the start cursor (G23). None for a new session."""
        conn = link.conn
        if row.stored_id is None:
            refused = False
            try:
                link.opened = await shapes.create(conn, row.thread_id, link.described)
            except RpcRefused:
                refused = True
            if refused:  # raised outside the handler: no context carries the refusal
                raise GatewayError("gateway_session_id")
            return None
        link.opened = await shapes.resume(conn, row.stored_id)
        self._check(row)  # no read starts past the bound
        return await self._start_cursor(link, row)

    async def _start_cursor(self, link: Link, row: Queued) -> str | None:
        cursor = row.cursor
        for _ in range(PAGES_MAX):
            refused, reason = False, None
            try:
                page = await shapes.transcript(link.conn, link.opened.live_id, cursor)
            except RpcRefused as refusal:
                refused, reason = True, refusal.reason
            if refused:
                if reason == "not_found" and cursor is None:
                    return None  # a session with no row yet
                raise GatewayError("gateway_transcript")
            if self._left(row.anchor) <= 0:
                raise _Late
            if page.next_cursor is not None:
                cursor = page.next_cursor
            if not page.rows:
                return cursor
            if page.next_cursor is None:
                raise GatewayError("gateway_transcript")  # rows with nowhere to go on
        raise GatewayError("gateway_transcript")  # more pages than the bound

    async def _frame(self, message_id: int, link: Link, body: str) -> bool:
        """The frame, then the write of its issue; True when admitted. Never sent twice."""
        issue = await self._submit(link, body, message_id)
        state, detail = issue
        db = self.env.db
        try:
            if state == "admitted":
                if await db.run(lambda s: turns.admit(s, message_id, detail)):
                    return True
                log.error("chat : %s : admission non écrite", refs.chat_message_ref(message_id))
                return False
            if await db.run(lambda s: turns.after_frame(s, message_id, state, detail)):
                note_state(message_id, state, detail)
            return False
        except Stopping:
            raise  # shutting down: `submitting` becomes `unknown` at the next start
        except Exception:
            # Not a shutdown: do not leave the message `submitting` until a restart.
            try:
                await db.run(lambda s: turns.after_frame(s, message_id, "unknown", "submit_lost"))
            except Exception:  # noqa: BLE001 - the sweep of the next start does it
                pass
            raise

    async def _submit(self, link: Link, body: str, message_id: int) -> tuple[str, str]:
        try:
            result = await shapes.submit(link.conn, link.opened.live_id, body, message_id)
        except RpcRefused as refusal:
            if refusal.reason in PRE_ADMISSION_REFUSALS:
                return "failed", "gateway_refused"
            return "unknown", "gateway_refused"
        except GatewayError:
            return "unknown", "submit_lost"
        except Exception as error:  # noqa: BLE001 - a bug: still uncertain, never resent
            log.error("chat : %s : envoi interrompu (%s)", refs.chat_message_ref(message_id),
                      type(error).__name__)
            return "unknown", "submit_lost"
        if result is shapes.NoAdmission:
            return "unknown", "submit_lost"
        return "admitted", result.admission_id
