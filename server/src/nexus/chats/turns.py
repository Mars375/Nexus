"""State changes of an outgoing chat message, one short transaction each (plan lot 2 PR 3, G14,
G16, G17, G19; spec §4.5, §4.6).

Every change opens its transaction with the guarded `UPDATE chat_messages … WHERE id = :id AND
direction = 'out' AND state = :expected`: in pysqlite's legacy mode that first write takes the
write lock with a fresh snapshot (finding 1 of PR 2), so the guard reads the latest committed
state. No row matched → `rollback`, nothing is written and the function says so: a gesture or a
deletion came first. Each function checks its transition against `transitions` before writing.

The functions take a fresh `Session` (no transaction open) and end it themselves; the clock is
this module's `now`, read once per write, which the tests replace. Nothing received is logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, aliased, sessionmaker

from nexus.chats import queries, store, transitions
from nexus.chats.models import PENDING, ChatMessage, ChatThread
from nexus.chats.retry_ledger import RetryLedger
from nexus.chats.turn_rows import Conclusion
from nexus.clock import now

log = logging.getLogger("nexus.chats")

_THREAD = text(
    "UPDATE chat_threads SET transcript_cursor = :cursor, hermes_session_id = :sid, "
    "hermes_profile = COALESCE(hermes_profile, :profile) WHERE id = :id "
    "AND (hermes_session_id IS NULL OR hermes_session_id = :sid) "
    "AND (hermes_profile IS NULL OR hermes_profile = :profile)"
)


@dataclass(frozen=True)
class Taken:
    """The issue of `take`: `submitting` (the frame may leave), `gone` (nothing written: the
    message was deleted or changed first) or `failed` with its code."""

    state: str
    code: str | None = None


def _guarded(session: Session, message_id: int, expected: str, target: str,
             code: str | None, *where, current: str | None = None, keep_code: bool = False,
             **values):
    """The first write of a transaction: the guarded `UPDATE`, returning the thread id of the
    message or None when no row matched (the caller rolls back). `keep_code`: the message keeps
    its code (an abandoned message still says why it was unknown). `current`: the code the
    message holds, which the table needs for `unknown → cancelled` and `→ lost`, and which the
    `UPDATE` then requires too (a readback made on an older code writes nothing)."""
    transitions.check(expected, target, code, current=current)
    if current is not None:
        where += (ChatMessage.state_code == current,)
    if not keep_code:
        values["state_code"] = code
    statement = (update(ChatMessage)
                 .where(ChatMessage.id == message_id, ChatMessage.direction == "out",
                        ChatMessage.state == expected, *where)
                 .values(state=target, **values)
                 .returning(ChatMessage.thread_id)
                 .execution_options(synchronize_session=False))
    return session.execute(statement).scalar()


def _one(session: Session, message_id: int, expected: str, target: str, code: str | None,
         *where, current: str | None = None, **values) -> bool:
    """One guarded change alone in its transaction."""
    try:
        if _guarded(session, message_id, expected, target, code, *where,
                    current=current, **values) is None:
            session.rollback()
            return False
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise
    return True


def restart_in_flight(factory: sessionmaker[Session]) -> int:
    """At startup, after `store.mark_restart`: every `submitting` message becomes `unknown`
    `restart_in_flight` (G17), the channel on or off: a frame may have left. Its admission id,
    start cursor and `settled_at` stay as they were (`unknown` is not final)."""
    transitions.check("submitting", "unknown", "restart_in_flight")
    with factory.begin() as session:
        result = session.execute(
            update(ChatMessage)
            .where(ChatMessage.direction == "out", ChatMessage.state == "submitting")
            .values(state="unknown", state_code="restart_in_flight")
            .execution_options(synchronize_session=False))
        count = result.rowcount or 0
    if count:
        log.info("chat : messages en cours d'envoi au démarrage, passés unknown "
                 "(restart_in_flight) : %d", count)
    return count


def fail_queued(session: Session, message_id: int, code: str) -> bool:
    """`queued → failed` with a code of before the frame (G21)."""
    # The anchor of a retry (`submitted_at`) does not outlive `queued` without a take (H2).
    return _one(session, message_id, "queued", "failed", code, settled_at=now(),
                submitted_at=None)


def _failed_take(session: Session, message_id: int, thread_id: int, profile: str) -> Taken:
    """After a refused write of the thread (rolled back): why, then `queued → failed`."""
    thread = session.get(ChatThread, thread_id, populate_existing=True)
    session.rollback()  # the read above began nothing, but leaves no snapshot either
    changed = thread is not None and thread.hermes_profile not in (None, profile)
    code = "profile_changed" if changed else "gateway_session_id"
    if fail_queued(session, message_id, code):
        return Taken("failed", code)
    return Taken("gone")


def take(session: Session, message_id: int, *, cursor: str | None, session_id: str,
         profile: str) -> Taken:
    """`queued → submitting` and, in the same transaction, the start cursor and the Hermes
    session of the thread (its profile only while none is set), just before the frame (G20)."""
    try:
        thread_id = _guarded(session, message_id, "queued", "submitting", None,
                             submitted_at=now())
        if thread_id is None:
            session.rollback()
            return Taken("gone")
        moved = session.execute(_THREAD, {"cursor": cursor, "sid": session_id,
                                          "profile": profile, "id": thread_id}).rowcount
        if moved != 1:
            session.rollback()
            return _failed_take(session, message_id, thread_id, profile)
        session.commit()
    except IntegrityError:  # the Hermes session already belongs to another thread
        session.rollback()
        return Taken("failed", "gateway_session_id") if fail_queued(
            session, message_id, "gateway_session_id") else Taken("gone")
    except SQLAlchemyError:
        session.rollback()
        raise
    return Taken("submitting")


def admit(session: Session, message_id: int, admission_id: str) -> bool:
    """`submitting → admitted` with the admission id the receipt gave."""
    return _one(session, message_id, "submitting", "admitted", None,
                admission_id=admission_id, admitted_at=now())


def after_frame(session: Session, message_id: int, target: str, code: str) -> bool:
    """`submitting → unknown` (lost answer, uncertain refusal) or `→ failed` (a refusal proven
    to come before any admission, G18: none yet)."""
    final = {"settled_at": now()} if target == "failed" else {}
    return _one(session, message_id, "submitting", target, code, **final)


def _admitted_as(admission_id: str):
    return ChatMessage.admission_id == admission_id


def wait_unknown(session: Session, message_id: int, admission_id: str, code: str) -> bool:
    """`admitted → unknown` (`reply_timeout`, `turn_lost`, `foreign_rows`), only for the
    admission the waiter holds."""
    return _one(session, message_id, "admitted", "unknown", code, _admitted_as(admission_id))


def _store_turn(session: Session, message_id: int, expected: str, admission_id: str,
                done: Conclusion, current: str | None) -> bool:
    """The three writes of the final write, in the caller's transaction; False when the guard
    found nothing (rolled back by the caller)."""
    at = now()
    thread_id = _guarded(session, message_id, expected, done.state, done.code,
                         _admitted_as(admission_id), current=current,
                         hermes_row_id=done.user_row_id,
                         settled_at=None if done.state in PENDING else at)
    if thread_id is None:
        return False
    if not done.replies:  # no new message: the thread keeps its count and its place
        return True
    session.add_all(
        ChatMessage(thread_id=thread_id, direction="in", author="helios", at=at,
                    body=reply.body, redacted=reply.redacted, truncated=reply.truncated,
                    state="received", in_reply_to=message_id, hermes_row_id=reply.row_id,
                    created_at=at)
        for reply in done.replies)
    session.flush()
    count = select(func.count()).select_from(ChatMessage).where(
        ChatMessage.thread_id == thread_id).scalar_subquery()
    session.execute(update(ChatThread).where(ChatThread.id == thread_id)
                    .values(message_count=count, last_message_at=at)
                    .execution_options(synchronize_session=False))
    return True


def settle(session: Session, message_id: int, expected: str, admission_id: str,
           done: Conclusion, *, current: str | None = None) -> str | None:
    """The final write of a turn, all or nothing (§5): the outgoing message, Helios's replies
    (`at = created_at` = the instant of this write, G16), then the counts of the thread. Returns
    the state written, or None when a gesture changed the state first (nothing is stored). A
    `current` is the code of an `unknown` message being read back; the table says which codes
    may be settled from (H4). A row already stored in the thread rolls everything back, then
    `admitted → unknown` `foreign_rows`; from `unknown`, per the code read: `foreign_rows`
    (recoded, nothing if it is already) from `reply_timeout` or `foreign_rows`, `lost` (nothing
    stored) from `turn_lost` (H7)."""
    try:
        if not _store_turn(session, message_id, expected, admission_id, done, current):
            session.rollback()
            return None
        session.commit()
    except IntegrityError:
        session.rollback()
        return _after_clash(session, message_id, expected, admission_id, current)
    except SQLAlchemyError:
        session.rollback()
        raise
    return done.state


def _after_clash(session: Session, message_id: int, expected: str, admission_id: str,
                 current: str | None) -> str | None:
    """What the final write becomes when a row of the turn is already stored (rolled back)."""
    if expected == "admitted":
        return "unknown" if wait_unknown(session, message_id, admission_id,
                                         "foreign_rows") else None
    if expected != "unknown":
        return None
    if current == "turn_lost":  # a closing: the turn is over, nothing of it is stored
        return "lost" if _one(session, message_id, "unknown", "lost", None,
                              _admitted_as(admission_id), current=current,
                              settled_at=now()) else None
    if current not in ("reply_timeout", "foreign_rows"):
        raise ValueError("lecture d'un code sans admission")  # never reached: `check` first
    if current == "foreign_rows":
        return "unknown"  # already said so: nothing to write
    return "unknown" if recode(session, message_id, admission_id, current,
                               "foreign_rows") else None


def resume_wait(session: Session, message_id: int, admission_id: str, current: str) -> bool:
    """`unknown → admitted` for a readback that found the turn still going (H7): the wait is
    resumed. `admitted_at` is kept (audit); only the admission and the code read are required."""
    return _one(session, message_id, "unknown", "admitted", None, _admitted_as(admission_id),
                current=current)


def recode(session: Session, message_id: int, admission_id: str, current: str,
           code: str) -> bool:
    """`unknown → unknown` with another code (`turn_lost`, `foreign_rows`), for the admission and
    the code read."""
    return _one(session, message_id, "unknown", "unknown", code, _admitted_as(admission_id),
                current=current)


def abandon(session: Session, message_id: int) -> bool:
    """`unknown → abandoned`, on Nexus's side only (G19): its code stays, the thread is free."""
    return _one(session, message_id, "unknown", "abandoned", None, keep_code=True,
                settled_at=now())


def retry(session: Session, message_id: int, retries: RetryLedger) -> datetime | None:
    """`failed → queued` for a retry (H2), under the ledger lock the caller holds. The guarded
    `UPDATE` is the first write: the message is outgoing, `failed`, has no admission (no frame
    ever left it) and is the latest outgoing one of its thread. Its code and `settled_at` are
    cleared and `submitted_at` becomes the anchor of the new bound. Then, still in the same
    transaction: the unique index (another message holds the thread), the capacity and the rate
    (a retry counts, with the ones of the ledger). Returns the instant of the retry, or None when
    the guard matched nothing (rolled back); raises `store.Refusal` after a rollback. The caller
    records the instant in the ledger once this returned."""
    at = now()
    later = aliased(ChatMessage)
    superseded = exists().where(later.thread_id == ChatMessage.thread_id,
                                later.direction == "out", later.id > ChatMessage.id)
    try:
        thread_id = _guarded(session, message_id, "failed", "queued", None,
                             ChatMessage.admission_id.is_(None), ~superseded,
                             submitted_at=at, settled_at=None)
        if thread_id is None:
            session.rollback()
            return None
        try:
            if queries.in_flight(session) > store.CAPACITY:
                raise store.capacity()
            store.check_rate(session, at, store.RATE_MAX - 1, retries)
        except store.Refusal:
            session.rollback()
            raise
        session.commit()
    except IntegrityError:  # another message holds the thread (the unique index)
        session.rollback()
        holder = queries.pending_of(session, session.scalar(
            select(ChatMessage.thread_id).where(ChatMessage.id == message_id)))
        session.rollback()
        raise store.holder_refusal(holder) from None
    except SQLAlchemyError:
        session.rollback()
        raise
    return at
