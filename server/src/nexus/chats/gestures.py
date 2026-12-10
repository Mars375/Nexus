"""Relire, the gesture that reads an `unknown` message again (plan lot 2 PR 4b-ii, H6, H7).

One pass, never a `prompt.submit`: a connection to the session of the thread (`session.resume`),
`prompt.receipt` for the admission the message holds, then by the receipt:

- `terminal`: the rows of the turn from the start cursor kept in the database (never moved by a
  gesture), the final write of `turns.settle` (`answered`, `failed_after_submit`, `cancelled`),
  or a recoding `foreign_rows` when they cannot be attributed (nothing if it already is);
- `unknown`: recoded `turn_lost` (the turn is lost, Hermes suspended the session);
- `queued`, `started`: the wait is resumed (`unknown → admitted`): a slot and a reservation first,
  then the write, then the connection of the gesture is handed to a `Waiter` whose deadline is
  at least the instant of the readback plus the maximum (`ChatWorker.deadlines`).

Only the codes that hold an admission are read (`states.READBACK_CODES`): without one no read can
find the turn (H6). A message already `admitted`, `answered`, `failed_after_submit` or `cancelled`
is answered as it is (idempotent), any other state is refused. Everything shared with the other
gestures (the bound, the shielded writes, the cleanup) is in `gesture_runner`; fixed words only.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.chats import gateway_shapes as shapes
from nexus.chats import states, turn_read, turns
from nexus.chats.gesture_runner import BODIES, GestureError, Outcome, Run
from nexus.chats.models import ChatMessage, ChatThread

IDEMPOTENT = frozenset({"admitted", "answered", "failed_after_submit", "cancelled"})


@dataclass(frozen=True)
class Seen:
    """What a gesture reads of the message and its thread under its guard."""

    state: str
    code: str | None
    admission_id: str | None
    body: str
    cursor: str | None
    stored_id: str | None


def read_seen(session: Session, message_id: int) -> Seen | None:
    row = session.execute(
        select(ChatMessage.state, ChatMessage.state_code, ChatMessage.admission_id,
               ChatMessage.body, ChatThread.transcript_cursor, ChatThread.hermes_session_id)
        .join(ChatThread, ChatThread.id == ChatMessage.thread_id)
        .where(ChatMessage.id == message_id, ChatMessage.direction == "out")).first()
    session.rollback()  # a read leaves no snapshot behind
    return None if row is None else Seen(*row)


def wrong_state() -> GestureError:
    return GestureError(409, "wrong_state",
                        "message : ce geste n'est pas permis dans son état actuel")


async def _seen(run: Run) -> Seen:
    found = await run.env.db.run(lambda session: read_seen(session, run.message_id))
    if found is None:
        raise GestureError(404, "not_found", "message introuvable")
    return found


async def _answer(run: Run) -> Outcome:
    """What a write that changed nothing leaves: the state as it is now."""
    now = await _seen(run)
    return Outcome(now.state, now.code)


async def readback(run: Run) -> Outcome:
    seen = await _seen(run)
    if seen.state in IDEMPOTENT:
        return Outcome(seen.state, seen.code)
    if (seen.state != "unknown" or seen.code not in states.READBACK_CODES
            or seen.admission_id is None):
        raise wrong_state()
    if seen.stored_id is None:  # an admission without a session: nothing to read it with
        raise GestureError(503, "gateway_session_id",
                           "session Hermes introuvable : geste non fait")
    link = await run.open(seen.stored_id)
    pages = None
    async with run.exchange():
        received = await shapes.receipt(link.conn, link.opened.live_id, seen.admission_id)
        if received.status == "terminal":
            pages = await turn_read.read_rows(link.conn, link.opened.live_id, seen.cursor,
                                              going=run.within)
            if not run.within():  # the reading stopped at the bound: not a whole turn
                raise TimeoutError
    if received.status == "terminal":
        return await _final(run, seen, turn_read.conclusion(received, pages, seen.body))
    if received.status == "unknown":
        return await _recode(run, seen, "turn_lost")
    return await _resume(run, seen)


async def _recode(run: Run, seen: Seen, code: str) -> Outcome:
    def record(done: bool) -> Outcome | None:
        return Outcome("unknown", code, wrote=True) if done else None

    await run.write(lambda session: turns.recode(
        session, run.message_id, seen.admission_id, seen.code, code), record)
    return run.progress.done or await _answer(run)


async def _final(run: Run, seen: Seen, done) -> Outcome:
    """The final write of a terminal receipt: the turn settled, or recoded when ambiguous."""
    if done.state == "unknown":  # not attributable: `foreign_rows`, nothing stored
        if seen.code == done.code:
            return await _answer(run)
        return await _recode(run, seen, done.code)

    def record(state: str | None) -> Outcome | None:
        if state is None or (state == "unknown" and seen.code == "foreign_rows"):
            return None  # nothing was written
        return Outcome(state, done.code if state == done.state else "foreign_rows", wrote=True)

    await run.write(lambda session: turns.settle(
        session, run.message_id, "unknown", seen.admission_id, done, current=seen.code), record)
    return run.progress.done or await _answer(run)


async def _resume(run: Run, seen: Seen) -> Outcome:
    """The turn is still going: its wait is resumed on the connection of this gesture."""
    worker, env = run.worker, run.env
    minutes = env.settings.chats.reply_max_minutes
    if not worker.claim(run.message_id, env.clock.now() + timedelta(minutes=minutes)):
        raise GestureError(409, "chat_capacity",
                           "capacité atteinte : quatre réponses déjà attendues ; "
                           "réessaie dans un instant")
    adopted = False
    try:
        def record(done: bool) -> Outcome | None:
            # A stop seen while writing: the wait only resumes at the next start (202).
            return Outcome("admitted", None, 202 if run.cancelled else 200,
                           wrote=True) if done else None

        await run.write(lambda session: turns.resume_wait(
            session, run.message_id, seen.admission_id, seen.code), record)
        if run.progress.done is None:  # a gesture or an abandon came first: nothing written
            return await _answer(run)
        adopted = worker.adopt(run.message_id, run.link)
        if adopted:
            run.handoff()
            return run.progress.done
        run.cancelled = True  # the worker stops: the socket is closed, no `detach`
        return replace(run.progress.done, status=202)
    finally:
        if not adopted:
            worker.unclaim(run.message_id)


BODIES["readback"] = readback
