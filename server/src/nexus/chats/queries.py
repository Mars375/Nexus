"""Read queries of the native chat (ADR-027; plan lot 2 PR 2, N13, N16, N17). Read-only.

A list goes by `last_message_at` then `id`, both descending; a thread by `at` then `id`,
ascending, with the pagination of the lot 1 (`conversations.queries.ordered_page`). Every
result is read whole (`.all()`, `.first()`, `.scalar()`) before anything else: an open cursor
keeps a read snapshot, which would make a later write of the same session fail at once instead
of waiting for the lock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from nexus.chats.models import PENDING, ChatMessage, ChatThread
from nexus.conversations import queries as conv_queries
from nexus.conversations import search as conv_search
from nexus.db import AwareDateTime

Position = conv_queries.Position
# Outgoing states that count against the capacity of 4 turns (spec §4.8): `unknown` waits for
# nothing, it holds its thread only.
IN_FLIGHT = ("queued", "submitting", "admitted")

_SEARCH = (
    "SELECT m.id AS id, m.thread_id AS thread_id, m.at AS at, m.author AS author, "
    "m.direction AS direction, t.title AS title, "
    "snippet(chat_fts, 0, char(2), char(3), '…', 24) AS snippet, bm25(chat_fts) AS score "
    "FROM chat_fts "
    "JOIN chat_messages m ON m.id = chat_fts.rowid "
    "JOIN chat_threads t ON t.id = m.thread_id "
    "WHERE chat_fts MATCH :match ORDER BY score, m.id DESC LIMIT :limit"
)


def get_thread(session: Session, thread_id: int) -> ChatThread | None:
    return session.scalars(select(ChatThread).where(ChatThread.id == thread_id)).first()


def list_page(session: Session, *, before: Position | None, limit: int
              ) -> tuple[list[ChatThread], Position | None]:
    """A page of threads, newest first; the next position when more remain."""
    query = select(ChatThread)
    if before is not None:
        query = query.where(or_(
            ChatThread.last_message_at < before.at,
            and_(ChatThread.last_message_at == before.at, ChatThread.id < before.id)))
    rows = session.scalars(query.order_by(ChatThread.last_message_at.desc(),
                                          ChatThread.id.desc()).limit(limit + 1)).all()
    if len(rows) <= limit:
        return list(rows), None
    last = rows[limit - 1]
    return list(rows[:limit]), Position(last.last_message_at.astimezone(UTC), last.id)


def _outgoing(thread_id: int):
    return and_(ChatMessage.thread_id == thread_id, ChatMessage.direction == "out")


def pending_of(session: Session, thread_id: int) -> ChatMessage | None:
    """The outgoing message that holds the thread (at most one, M10), else None."""
    return session.scalars(select(ChatMessage).where(
        _outgoing(thread_id), ChatMessage.state.in_(PENDING))).first()


def is_latest_outgoing(session: Session, thread_id: int, message_id: int) -> bool:
    """Whether no outgoing message of the thread has a greater id (a retry goes to the last one
    only, H2)."""
    last = session.scalar(select(func.max(ChatMessage.id)).where(_outgoing(thread_id)))
    return last == message_id


def current_outgoing(session: Session, thread_id: int) -> ChatMessage | None:
    """The outgoing message in progress, else the last outgoing one by id (N13)."""
    return pending_of(session, thread_id) or session.scalars(
        select(ChatMessage).where(_outgoing(thread_id))
        .order_by(ChatMessage.id.desc()).limit(1)).first()


def by_key(session: Session, thread_id: int, client_key: str) -> ChatMessage | None:
    return session.scalars(select(ChatMessage).where(
        ChatMessage.thread_id == thread_id, ChatMessage.client_key == client_key)).first()


def in_flight(session: Session) -> int:
    """Outgoing messages of every thread that hold a turn (`queued`, `submitting`, `admitted`)."""
    return int(session.scalar(select(func.count()).select_from(ChatMessage).where(
        ChatMessage.direction == "out", ChatMessage.state.in_(IN_FLIGHT))) or 0)


def sent_since(session: Session, since: datetime) -> tuple[int, datetime | None]:
    """Outgoing rows created strictly after `since`, whatever their state or thread, and the
    oldest of them (N10). Compared on the stored UTC text: `AwareDateTime` writes UTC ISO-8601
    with a fixed shape, so text order is instant order."""
    count, oldest = session.execute(select(func.count(), func.min(ChatMessage.created_at)).where(
        ChatMessage.direction == "out", ChatMessage.created_at > since)).one()
    return int(count or 0), oldest


def message_page(session: Session, thread_id: int, *, after: Position | None,
                 before: Position | None, limit: int) -> tuple[list[ChatMessage], bool, bool]:
    return conv_queries.ordered_page(session, ChatMessage, ChatMessage.thread_id == thread_id,
                                     after=after, before=before, limit=limit)


def locate(session: Session, message_id: int) -> tuple[ChatMessage, ChatThread] | None:
    row = session.execute(select(ChatMessage, ChatThread)
                          .join(ChatThread, ChatThread.id == ChatMessage.thread_id)
                          .where(ChatMessage.id == message_id)).first()
    return None if row is None else (row[0], row[1])


@dataclass(frozen=True)
class Hit:
    id: int
    thread_id: int
    at: datetime
    author: str
    direction: str
    title: str | None
    snippet: str
    score: float


def search(session: Session, match: str, *, limit: int) -> list[Hit]:
    """Best match first (bm25 ascending), then the newest message (N17)."""
    statement = text(_SEARCH).columns(at=AwareDateTime())
    rows = session.execute(statement, {"match": match, "limit": limit}).mappings().all()
    return [Hit(**{**row, "snippet": conv_search.cut_snippet(row["snippet"] or "")})
            for row in rows]
