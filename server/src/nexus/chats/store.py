"""Writes of the native chat and their transactions (ADR-027; plan lot 2 PR 2, N6, N9, N10, N15,
N18, N20).

The connection runs in pysqlite's legacy transaction mode: a read takes neither a lock nor a
snapshot, and `BEGIN` is only sent before the first write, which then waits for the write lock
(5 s) with a fresh snapshot. Hence "write first, count next" (N9): the `INSERT` of the message
takes the lock, and the counts that follow in the same transaction see the latest committed
state, ours included; nobody else can commit meanwhile. The reads made before the `INSERT`
(`check_turn`) are a comfort for the order of the codes only: the transaction is the truth.

A race lost on a unique index or a foreign key is settled by reading again, never by parsing
SQLite's message. The clock is read through this module's `now`, which the tests replace.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nexus.chats import queries
from nexus.chats.compose import Composed
from nexus.chats.models import TITLE_MAX, ChatMessage, ChatThread
from nexus.chats.retry_ledger import RetryLedger
from nexus.clock import now
from nexus.conversations import masking

log = logging.getLogger("nexus.chats")

CHANNEL = "hermes-gateway"
CAPACITY = 4
RATE_MAX = 30
RATE_WINDOW = timedelta(hours=1)

_DELETE = text(
    "DELETE FROM chat_threads WHERE id = :id AND NOT EXISTS (SELECT 1 FROM chat_messages "
    "WHERE thread_id = :id AND direction = 'out' AND state IN ('submitting', 'admitted')) "
    "RETURNING message_count"
)
# FTS5's 'delete' command leaves the terms in the segments until a rebuild.
_REBUILD = text("INSERT INTO chat_fts(chat_fts) VALUES('rebuild')")


class Refusal(Exception):
    """A refusal of state, answered with fixed words (never a received value)."""

    def __init__(self, status: int, code: str, message: str,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


class ThreadGone(LookupError):
    """The thread does not exist (anymore)."""


def reply_pending() -> Refusal:
    return Refusal(409, "reply_pending",
                   "discussion : un message attend encore sa réponse ; réessaie ensuite")


def _turn_unsettled() -> Refusal:
    return Refusal(409, "turn_unsettled",
                   "discussion : le tour précédent est dans un état inconnu ; règle-le d'abord")


def capacity() -> Refusal:
    return Refusal(409, "chat_capacity",
                   f"discussions : {CAPACITY} tours en cours au plus ; réessaie plus tard")


def _client_key_reused() -> Refusal:
    return Refusal(409, "client_key_reused",
                   "client_key : déjà utilisée pour un autre message de cette discussion")


def _rate_limited(oldest: datetime | None, at: datetime) -> Refusal:
    # Seconds until the oldest send of the window leaves it; at least one, whole seconds.
    left = 1 if oldest is None else math.ceil(  # elapsed time: UTC, never wall-clock time
        (oldest.astimezone(UTC) + RATE_WINDOW - at.astimezone(UTC)).total_seconds())
    return Refusal(429, "chat_rate_limited",
                   f"discussions : {RATE_MAX} envois par heure au plus ; réessaie plus tard",
                   {"Retry-After": str(max(1, left))})


def create_thread(session: Session, actor: str, title: str | None) -> ChatThread:
    """A new empty thread, at the top of the list (M3); its title masked, never sent (N15)."""
    at = now()
    thread = ChatThread(channel=CHANNEL, agent="helios", created_by=actor, created_at=at,
                        last_message_at=at, message_count=0,
                        title=masking.mask_field(title, TITLE_MAX))
    session.add(thread)
    session.commit()
    return thread


def replay(session: Session, thread_id: int, client_key: str, masked: str
           ) -> ChatMessage | None:
    """The message this key already wrote with the same masked body; a refusal when the key
    wrote something else (N6); None when the key is new."""
    found = queries.by_key(session, thread_id, client_key)
    if found is None:
        return None
    if found.body != masked:
        raise _client_key_reused()
    return found


def holder_refusal(holder: ChatMessage | None) -> Refusal:
    if holder is not None and holder.state == "unknown":
        return _turn_unsettled()
    return reply_pending()


def check_rate(session: Session, at: datetime, allowed: int,
               retries: RetryLedger | None = None) -> None:
    """Refuse when the lines of the hour, plus the retries of the ledger, exceed `allowed`."""
    cutoff = at.astimezone(UTC) - RATE_WINDOW
    count, oldest = queries.sent_since(session, cutoff)
    if retries is not None:
        again = retries.since(cutoff)
        count += len(again)
        oldest = min([oldest, *again] if oldest is not None else again, default=None)
    if count > allowed:
        raise _rate_limited(oldest, at)


def check_turn(session: Session, thread_id: int, retries: RetryLedger | None = None) -> None:
    """The refusals of state read before any write (N3, steps 10 to 12; N8): a message in
    progress in this thread, 4 turns in progress, 30 sends in the hour."""
    holder = queries.pending_of(session, thread_id)
    if holder is not None:
        raise holder_refusal(holder)
    if queries.in_flight(session) >= CAPACITY:
        raise capacity()
    check_rate(session, now(), RATE_MAX - 1, retries)


def _lost(session: Session, thread_id: int, client_key: str, masked: str) -> ChatMessage:
    """After an `IntegrityError` (rolled back): what won (N9)."""
    found = replay(session, thread_id, client_key, masked)
    if found is not None:
        return found
    if queries.get_thread(session, thread_id) is None:
        raise ThreadGone  # deleted between the read and the INSERT (foreign key)
    # The message in progress may already have settled: `reply_pending`, the view reads again.
    raise holder_refusal(queries.pending_of(session, thread_id))


def enqueue(session: Session, thread_id: int, actor: str, composed: Composed,
            client_key: str, retries: RetryLedger | None = None) -> tuple[ChatMessage, bool]:
    """Write the outgoing message `queued`, then count under the write lock (N9). Returns the
    message and whether it was just created (False: a replay that won the race)."""
    at = now()
    message = ChatMessage(thread_id=thread_id, direction="out", author=actor, at=at,
                          body=composed.masked, redacted=composed.changed, truncated=False,
                          state="queued", client_key=client_key, created_at=at)
    session.add(message)
    try:
        session.flush()  # the first write: BEGIN, then the write lock
    except IntegrityError:
        session.rollback()
        return _lost(session, thread_id, client_key, composed.masked), False
    try:
        if queries.in_flight(session) > CAPACITY:
            raise capacity()
        check_rate(session, at, RATE_MAX, retries)
    except Refusal:
        session.rollback()
        raise
    count = select(func.count()).select_from(ChatMessage).where(
        ChatMessage.thread_id == thread_id).scalar_subquery()
    session.execute(update(ChatThread).where(ChatThread.id == thread_id)
                    .values(message_count=count, last_message_at=at)
                    .execution_options(synchronize_session=False))
    session.commit()
    return message, True


def _rebuild(session: Session) -> None:
    session.execute(_REBUILD)


def delete_thread(session: Session, thread_id: int) -> int:
    """Delete the thread and its messages in one transaction, unless a message is being sent or
    awaits its answer (N18); returns how many messages went with it. The `DELETE` is the first
    write (one statement, so the condition and the deletion cannot be separated), the FTS
    rebuild belongs to the same transaction: a failed rebuild cancels the whole deletion."""
    try:
        row = session.execute(_DELETE, {"id": thread_id}).first()
        if row is None:
            session.rollback()
            if queries.get_thread(session, thread_id) is None:
                raise ThreadGone
            raise Refusal(409, "reply_pending",
                          "discussion : un message est en cours d'envoi ; supprime-la ensuite")
        _rebuild(session)
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise
    return int(row[0])


def mark_restart(factory: sessionmaker[Session]) -> int:
    """At startup, every outgoing `queued` message becomes `failed` `restart_not_sent`: nothing
    left (N20). The other states belong to the worker of PR 3."""
    with factory.begin() as session:
        result = session.execute(
            update(ChatMessage)
            .where(ChatMessage.direction == "out", ChatMessage.state == "queued")
            .values(state="failed", state_code="restart_not_sent", settled_at=now(),
                    submitted_at=None)  # a retry anchor does not outlive `queued`
            .execution_options(synchronize_session=False))
        count = result.rowcount or 0
    if count:
        log.info("chat : messages en file non envoyés au démarrage, passés failed "
                 "(restart_not_sent) : %d", count)
    return count
