"""The gestures that talk to Hermes: Relire (plan lot 2 PR 4b-ii, H6, H7), then Arrêter and Clore
(PR 4c, H12, H13), described after Relire.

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

Arrêter (`stop`, `admitted` or `unknown` `reply_timeout`): the receipt first; `started` with a
generation gets `session.interrupt` for that generation only, so the turn of another surface is
never stopped (a `stale_generation` refusal means the turn already settled); `queued` is refused
(`turn_not_started`). The gesture never writes `cancelled` on an `admitted` message: the wait,
still attached, reads the terminal receipt and writes the end. On `unknown` the receipt is read
again every `FOLLOW_EVERY` seconds for `FOLLOW_SECONDS` in all (calls included), and the end
is written as Relire does.

Clore (`resolve_lost`, `unknown` `turn_lost`): a `unknown` receipt with a generation gets
`prompt.resolve_unknown` with that generation; a turn Hermes already settled needs no frame. Only
`answered` (a completed turn whose reply is attributed) or `lost` is ever written, nothing else
is in the table from `turn_lost`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.chats import gateway_shapes as shapes
from nexus.chats import states, turn_read, turns
from nexus.chats.gateway_client import RpcRefused
from nexus.chats.gesture_runner import BODIES, WORDS, Accepted, GestureError, Outcome, Run
from nexus.chats.link import Link
from nexus.chats.models import ChatMessage, ChatThread
from nexus.chats.turn_rows import Conclusion

# The states a gesture answers as they are (idempotent), by gesture.
IDEMPOTENT = frozenset({"admitted", "answered", "failed_after_submit", "cancelled"})
DONE = {"readback": IDEMPOTENT, "stop": frozenset({"cancelled"}),
        "resolve_lost": frozenset({"lost", "answered"})}
FOLLOW_EVERY = 2.0  # seconds between two receipts read after a stop of an `unknown` message
FOLLOW_SECONDS = 10.0  # ... on the monotonic clock, pauses and calls together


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


async def _opened(run: Run, seen: Seen) -> Link:
    if seen.stored_id is None:  # an admission without a session: nothing to read it with
        raise GestureError(503, "gateway_session_id", WORDS["gateway_session_id"])
    return await run.open(seen.stored_id)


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
    link = await _opened(run, seen)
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


async def _read(run: Run, link: Link, seen: Seen, received: shapes.Receipt) -> Conclusion:
    """The rows of a terminal turn, within the bound of the exchanges."""
    async with run.exchange():
        pages = await turn_read.read_rows(link.conn, link.opened.live_id, seen.cursor,
                                          going=run.within)
        if not run.within():  # the reading stopped at the bound: not a whole turn
            raise TimeoutError
    return turn_read.conclusion(received, pages, seen.body)


async def _interrupt(run: Run, link: Link, received: shapes.Receipt, known: Outcome) -> None:
    """`session.interrupt` for the generation of our turn; a stale one means it already settled.
    Without a generation nothing designates our turn: nothing is sent."""
    generation = received.execution_generation
    if generation is None:
        raise GestureError(503, "gateway_protocol", WORDS["gateway_protocol"])
    if not run.within():  # no frame with effect leaves past the bound
        raise TimeoutError
    run.effect(known)  # from here a cut is a 202 with the state known
    try:
        await shapes.interrupt(link.conn, link.opened.live_id, generation)
    except RpcRefused as refused:
        if refused.reason != "stale_generation":
            raise
    run.confirm()
    run.progress.asked = True  # only once Hermes answered: a missing reply is never "asked"


async def stop(run: Run) -> Outcome:
    seen = await _seen(run)
    if seen.state == "cancelled":
        return Outcome(seen.state, seen.code)
    if "stop" not in states.actions_for(seen.state, seen.code) or seen.admission_id is None:
        raise wrong_state()
    link = await _opened(run, seen)
    asked = False
    async with run.exchange():
        received = await shapes.receipt(link.conn, link.opened.live_id, seen.admission_id)
        if received.status == "queued":  # `session.interrupt` would stop another turn
            raise GestureError(409, "turn_not_started", "le tour n'a pas commencé chez Hermes ; "
                               "attends ou abandonne-le")
        if received.status == "started":
            await _interrupt(run, link, received, Outcome(seen.state, seen.code))
            asked = True
    if seen.state == "admitted":  # the wait, still attached, writes the end
        return Outcome(seen.state, seen.code, 202, asked=asked)
    return await _follow(run, link, seen, received, asked)


async def _follow(run: Run, link: Link, seen: Seen, received: shapes.Receipt,
                  asked: bool) -> Outcome:
    """After a stop of an `unknown` message (no wait is attached): read the receipt again for
    `FOLLOW_SECONDS`, calls included (the monotonic clock of the worker), and write the end like
    Relire does. Each pause and call is bounded by what is left of it; the end is a 202."""
    clock = run.env.clock
    end = clock.monotonic() + FOLLOW_SECONDS
    while True:
        if received.status == "terminal":
            return await _final(run, seen, await _read(run, link, seen, received))
        if received.status == "unknown":
            return await _recode(run, seen, "turn_lost")
        left = end - clock.monotonic()
        if left <= 0:
            break
        async with run.exchange():
            async with asyncio.timeout(left):
                await clock.sleep(min(FOLLOW_EVERY, left))
                if not run.within():  # the sleep may have used up the bound
                    raise TimeoutError
                received = await shapes.receipt(link.conn, link.opened.live_id,
                                                seen.admission_id)
    return Outcome(seen.state, seen.code, 202, asked=asked)


async def _resolve(run: Run, link: Link, seen: Seen, received: shapes.Receipt) -> shapes.Receipt:
    generation = received.execution_generation
    if generation is None:
        raise GestureError(503, "gateway_protocol", WORDS["gateway_protocol"])
    if not run.within():  # no frame with effect leaves past the bound
        raise TimeoutError
    run.effect(Outcome(seen.state, seen.code))
    resolved = await shapes.resolve_unknown(link.conn, link.opened.live_id, seen.admission_id,
                                            generation)
    run.confirm()
    if resolved.status != "terminal":  # nothing is written: Clore again reads it
        raise Accepted
    return resolved


async def resolve_lost(run: Run) -> Outcome:
    seen = await _seen(run)
    if seen.state in DONE["resolve_lost"]:
        return Outcome(seen.state, seen.code)
    if ("resolve_lost" not in states.actions_for(seen.state, seen.code)
            or seen.admission_id is None):
        raise wrong_state()
    link = await _opened(run, seen)
    done = None
    async with run.exchange():
        received = await shapes.receipt(link.conn, link.opened.live_id, seen.admission_id)
        if received.status in ("queued", "started"):
            raise GestureError(409, "turn_not_lost", "le tour n'est plus perdu chez Hermes ; "
                               "abandonne-le ou attends")
        if received.status == "unknown":
            received = await _resolve(run, link, seen, received)
    if received.outcome == "completed":  # only a completed turn can hold a reply to keep
        done = await _read(run, link, seen, received)
    if done is None or done.state != "answered":
        done = Conclusion("lost", None, None, ())  # nothing is stored, the thread is free

    def record(written: str | None) -> Outcome | None:
        return None if written is None else Outcome(written, None, wrote=True)

    await run.write(lambda session: turns.settle(
        session, run.message_id, "unknown", seen.admission_id, done, current="turn_lost"), record)
    return run.progress.done or await _answer(run)


BODIES["readback"] = readback
BODIES["stop"] = stop
BODIES["resolve_lost"] = resolve_lost
