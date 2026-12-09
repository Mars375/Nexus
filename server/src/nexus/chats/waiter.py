"""The attached wait of one admitted message (plan lot 2 PR 3d, G24; spec §4.6, §4.8).

The waiter keeps its connection attached to the session, so that the gateway answers `-32601`
to a question of the server (nothing is ever approved), and asks `prompt.receipt` every
`RECEIPT_SECONDS`. Its deadline is `admitted_at + NEXUS_CHAT_REPLY_MAX_MINUTES`, a persistent
instant: a restart opens no new window. It bounds the whole wait: a receipt or rows that
come back after it are not written as an answer (`reply_timeout`). A cut
reconnects (`attach`, `session.resume`) at most once per `RECONNECT_SECONDS`, until the deadline.

Every turn of the loop reads the message again: when it is no longer the `admitted` message of
this admission (a gesture of PR 4), the wait ends and writes nothing. A receipt `unknown` ends it
in `turn_lost`, the deadline in `reply_timeout`, a `terminal` receipt in the final write (the
rows are read again from the start cursor kept in the database, attributed strictly, G15; the
write is `turns.settle`, all or nothing). More than `PAGES_MAX` pages, or a page of rows with no
next cursor, cannot be attributed: `unknown` `foreign_rows`, nothing stored. Left as they are,
until the deadline gives `reply_timeout` (the plan does not say; nothing is stored): a receipt
or a transcript the gateway refuses, a connection that cannot be reopened (a permanent code
included).

On a normal end the session is detached; cancelled (the worker stops), only the socket is
closed. The message stays `admitted`. Logs: references, counts and fixed codes only (G27).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.chats import gateway_shapes as shapes
from nexus.chats import turns
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gateway_client import RpcRefused
from nexus.chats.link import Env, Link, Stopping, resume_link
from nexus.chats.models import ChatMessage, ChatThread
from nexus.chats.turn_rows import Conclusion, attribute, conclude
from nexus.conversations import refs

log = logging.getLogger("nexus.chats")

RECEIPT_SECONDS = 5.0
RECONNECT_SECONDS = 30.0
PAGES_MAX = 100
_NOTED = frozenset({"failed", "failed_after_submit", "unknown"})


@dataclass(frozen=True)
class Watched:
    """What one turn of the loop reads of the message and its thread."""

    state: str
    admission_id: str | None
    admitted_at: datetime | None
    body: str
    cursor: str | None
    stored_id: str | None


def read_watched(session: Session, message_id: int) -> Watched | None:
    row = session.execute(
        select(ChatMessage.state, ChatMessage.admission_id, ChatMessage.admitted_at,
               ChatMessage.body, ChatThread.transcript_cursor, ChatThread.hermes_session_id)
        .join(ChatThread, ChatThread.id == ChatMessage.thread_id)
        .where(ChatMessage.id == message_id, ChatMessage.direction == "out")).first()
    session.rollback()  # a read leaves no snapshot behind
    return None if row is None else Watched(*row)


class Waiter:
    """`run` ends when the message is settled, handed to a gesture, or the task is cancelled.
    `link` is the connection of the send (already attached), or None: it then connects."""

    def __init__(self, env: Env, message_id: int, link: Link | None = None) -> None:
        self.env = env
        self.message_id = message_id
        self.link = link
        self._refused = 0  # questions of the server answered `-32601`, over every connection
        self._cancelled = False

    async def run(self) -> None:
        try:
            await self._loop()
        except Stopping:
            self._cancelled = True  # the worker is stopping: close the socket, no `detach`
        except asyncio.CancelledError:
            self._cancelled = True
            raise
        finally:
            await self._release()

    def _note(self, state: str | None, code: str | None) -> None:
        if state in _NOTED:
            log.info("chat : %s → %s (%s)", refs.chat_message_ref(self.message_id), state, code)

    async def _loop(self) -> None:
        env, clock = self.env, self.env.clock
        reconnected: float | None = None  # monotonic instant of the last reconnection attempt
        while True:
            row = await env.db.run(lambda s: read_watched(s, self.message_id))
            if row is None or row.state != "admitted" or row.admission_id is None:
                return  # a gesture came first, or the message is gone: nothing to write
            left = self._left(row)
            if left <= 0:
                await self._unknown(row, "reply_timeout")
                return
            if self.link is None:
                started = clock.monotonic()
                if reconnected is not None and started - reconnected < RECONNECT_SECONDS:
                    await clock.sleep(min(RECEIPT_SECONDS, left,
                                          reconnected + RECONNECT_SECONDS - started))
                    continue
                reconnected = started
                await self._reconnect(row)
                if self.link is None:
                    left = self._left(row)  # the attempt may have used what was left
                    if left <= 0:
                        await self._unknown(row, "reply_timeout")
                        return
                    await clock.sleep(min(RECEIPT_SECONDS, left))
                    continue
            if await self._poll(row):
                return

    def _left(self, row: Watched) -> float:
        """Seconds to the deadline, from the persistent instant (UTC, never wall-clock time)."""
        minutes = self.env.settings.chats.reply_max_minutes
        deadline = row.admitted_at.astimezone(UTC) + timedelta(minutes=minutes)
        return (deadline - self.env.clock.now()).total_seconds()

    async def _reconnect(self, row: Watched) -> None:
        if row.stored_id is None:
            return
        try:
            self.link = await resume_link(self.env, row.stored_id)
        except GatewayError:
            self.link = None  # tried again later, until the deadline

    async def _drop(self) -> None:
        """Forget the connection (cut, or broken answer): it is reopened by the loop."""
        link, self.link = self.link, None
        if link is not None:
            self._refused += link.conn.refused_questions
            await link.close()

    async def _poll(self, row: Watched) -> bool:
        """Listen, then read the receipt once; True when the wait is over. The remaining time is
        read again before each step: a reconnection or the idle may have used it up."""
        link = self.link
        received, cut = None, False
        left = self._left(row)
        if left <= 0:
            await self._unknown(row, "reply_timeout")
            return True
        try:
            await link.conn.idle(min(RECEIPT_SECONDS, left))
            if self._left(row) <= 0:  # no receipt for an answer nobody will take
                await self._unknown(row, "reply_timeout")
                return True
            received = await shapes.receipt(link.conn, link.opened.live_id, row.admission_id)
        except GatewayError:
            cut = True
        except RpcRefused:
            return False  # refused: the deadline decides
        if cut:
            await self._drop()
            return False
        if self._left(row) <= 0:  # the deadline bounds the whole wait, the answer included
            await self._unknown(row, "reply_timeout")
            return True
        if received.status == "unknown":
            await self._unknown(row, "turn_lost")
            return True
        if received.status != "terminal":
            return False  # `queued` and `started` never conclude, whatever rows already follow
        return await self._conclude(row, received)

    async def _unknown(self, row: Watched, code: str) -> None:
        done = await self.env.db.run(
            lambda s: turns.wait_unknown(s, self.message_id, row.admission_id, code))
        if done:
            self._note("unknown", code)

    async def _conclude(self, row: Watched, received: shapes.Receipt) -> bool:
        """The rows of the turn, read again from the start cursor kept in the database."""
        pages, cut = [], False
        cursor = row.cursor
        try:
            for _ in range(PAGES_MAX):
                if self._left(row) <= 0:
                    break
                page = await shapes.transcript(self.link.conn, self.link.opened.live_id, cursor)
                pages.append(page)
                if not page.rows:
                    break
                if page.next_cursor is None:
                    pages = None  # a page of rows with nowhere to go on: not attributable
                    break
                cursor = page.next_cursor
            else:
                pages = None  # more pages than the bound: not attributable either
        except GatewayError:
            cut = True
        except RpcRefused:
            return False  # unreadable now: read again at the next receipt
        if cut:
            await self._drop()
            return False
        if self._left(row) <= 0:  # the rows came too late: nothing is stored as an answer
            await self._unknown(row, "reply_timeout")
            return True
        done = (Conclusion("unknown", "foreign_rows", None, ()) if pages is None
                else conclude(received, attribute(pages, row.body)))
        def write(session: Session) -> tuple[str | None, str | None]:
            # The last look at the deadline, under the lock: the wait for it may have been long.
            if self._left(row) <= 0:
                late = turns.wait_unknown(session, self.message_id, row.admission_id,
                                          "reply_timeout")
                return ("unknown" if late else None), "reply_timeout"
            state = turns.settle(session, self.message_id, "admitted", row.admission_id, done)
            return state, done.code if state == done.state else "foreign_rows"

        state, code = await self.env.db.run(write)
        self._note(state, code)
        return True

    async def _release(self) -> None:
        """End of the wait: detach (unless cancelled), close, count the refused questions."""
        link = self.link
        try:
            if link is not None and not self._cancelled:
                try:
                    await shapes.detach(link.conn, link.opened.live_id,
                                        link.opened.subscription_id)
                except (GatewayError, RpcRefused):
                    pass
        finally:  # also when cancelled in the detach: the socket is always closed
            await self._drop()
        if self._refused:
            log.info("chat : %s : %d questions de la passerelle refusées",
                     refs.chat_message_ref(self.message_id), self._refused)
