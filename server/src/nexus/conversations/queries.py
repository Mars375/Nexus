"""Read queries of the conversation index for the API (ADR-025, PR 4). Read-only.

Order is total: a list goes by `last_message_at` then `id`, both descending; a thread by `at`
then `id`, ascending. A cursor keeps the values of the row it names, never its handle: a
conversation that receives a message between two pages moves to the top (seen by a refresh of
the first page) and never comes twice. Every result is read whole (`.all()`, `.first()`,
`.scalar()`) before the session ends: a lazy iterator would keep a reader open and hold back
the WAL checkpoint of the purge.

The rows of a hidden source (no setting, or no reader yet: O3) are never returned: each
function takes the visible sources and filters on them.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from nexus.conversations.models import Conversation, ConversationMessage

CURSOR_MAX = 80
_CURSOR = re.compile(r"(?P<kind>c1|m1)\.(?P<at>[0-9TZ:+.\-]{20,40})\.(?P<id>[0-9]{1,12})")
_REF = re.compile(r"nx-conv-(?P<id>[0-9]{1,12})")
_MSG_REF = re.compile(r"nx-msg-(?P<id>[0-9]{1,12})", re.ASCII)


class InvalidCursor(ValueError):
    """The received cursor is not one we issued (never echoed back)."""


@dataclass(frozen=True)
class Position:
    """A place in an ordered list: `(instant in UTC, row id)`."""

    at: datetime
    id: int

    def encode(self, kind: str) -> str:
        return f"{kind}.{self.at.astimezone(UTC).isoformat()}.{self.id}"

    @classmethod
    def decode(cls, raw: str, kind: str) -> Position:
        """`kind` is `c1` (a list of conversations) or `m1` (a thread)."""
        match = _CURSOR.fullmatch(raw) if len(raw) <= CURSOR_MAX else None
        if match is None or match["kind"] != kind:
            raise InvalidCursor
        try:
            at = datetime.fromisoformat(match["at"])
            if at.utcoffset() is None:
                raise InvalidCursor
            # Near year 1 or 9999 the UTC instant may not exist: OverflowError, never a 500.
            return cls(at.astimezone(UTC), int(match["id"]))
        except (ValueError, OverflowError):
            raise InvalidCursor from None


def parse_ref(raw: str) -> int | None:
    """The row id of `nx-conv-<n>` (ASCII digits, the prefix required), else None."""
    match = _REF.fullmatch(raw)
    return int(match["id"]) if match else None


def parse_message_ref(raw: str) -> int | None:
    """The row id of `nx-msg-<n>` (ASCII digits, the prefix required), else None."""
    match = _MSG_REF.fullmatch(raw)
    return int(match["id"]) if match else None


def locate_message(session: Session, message_id: int, visible: Collection[str]
                   ) -> tuple[ConversationMessage, Conversation] | None:
    """A message and its conversation, when its source is visible (O3); else None."""
    if not visible:
        return None
    row = session.execute(
        select(ConversationMessage, Conversation)
        .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
        .where(ConversationMessage.id == message_id, _visible(Conversation.source, visible))
    ).first()
    return None if row is None else (row[0], row[1])


def _visible(column, visible: Collection[str]):
    return column.in_(sorted(visible))


def list_page(session: Session, *, visible: Collection[str], source: str | None,
              workspace: str | None, before: Position | None,
              limit: int) -> tuple[list[Conversation], Position | None]:
    """A page of conversations, newest first; the next position when more remain. A
    conversation without `last_message_at` (never made by the ingestion) is not listed (O4)."""
    if not visible or (source is not None and source not in visible):
        return [], None
    query = select(Conversation).where(
        Conversation.last_message_at.is_not(None), _visible(Conversation.source, visible))
    if source is not None:
        query = query.where(Conversation.source == source)
    if workspace is not None:
        query = query.where(Conversation.workspace == workspace)
    if before is not None:
        query = query.where(or_(
            Conversation.last_message_at < before.at,
            and_(Conversation.last_message_at == before.at, Conversation.id < before.id)))
    rows = session.scalars(query.order_by(Conversation.last_message_at.desc(),
                                          Conversation.id.desc()).limit(limit + 1)).all()
    if len(rows) <= limit:
        return list(rows), None
    last = rows[limit - 1]
    return list(rows[:limit]), Position(last.last_message_at.astimezone(UTC), last.id)


def get_conversation(session: Session, conversation_id: int,
                     visible: Collection[str]) -> Conversation | None:
    if not visible:
        return None
    return session.scalars(select(Conversation).where(
        Conversation.id == conversation_id, _visible(Conversation.source, visible))).first()


def _key(row) -> Position:
    return Position(row.at.astimezone(UTC), row.id)


def _after(model, position: Position, *, strict: bool = True):
    at, row = model.at, model.id
    return or_(at > position.at, and_(at == position.at,
                                      row > position.id if strict else row >= position.id))


def _before(model, position: Position, *, strict: bool = True):
    at, row = model.at, model.id
    return or_(at < position.at, and_(at == position.at,
                                      row < position.id if strict else row <= position.id))


def ordered_page(session: Session, model, mine, *, after: Position | None,
                 before: Position | None, limit: int) -> tuple[list, bool, bool]:
    """A page of the rows of `model` matching `mine`, ordered by `(model.at, model.id)`:
    `(rows in order, more before, more after)`. Without a cursor: the last `limit`. Shared by
    a thread of the index and a native discussion (plan lot 2 PR 2, N16)."""
    query = select(model).where(mine)
    ascending = (model.at, model.id)
    descending = (model.at.desc(), model.id.desc())
    if after is not None:
        rows = list(session.scalars(query.where(_after(model, after)).order_by(*ascending)
                                    .limit(limit + 1)).all())
    else:
        if before is not None:
            query = query.where(_before(model, before))
        rows = list(session.scalars(query.order_by(*descending).limit(limit + 1)).all())
        rows.reverse()
    extra = len(rows) > limit
    if extra:
        rows = rows[:limit] if after is not None else rows[1:]

    def any_where(condition) -> bool:
        return bool(session.scalar(select(exists().where(mine, condition))))

    if rows:
        more_before = (extra and after is None) or any_where(_before(model, _key(rows[0])))
        more_after = (extra and after is not None) or any_where(_after(model, _key(rows[-1])))
    else:
        more_before = after is not None and any_where(_before(model, after, strict=False))
        more_after = before is not None and any_where(_after(model, before, strict=False))
    return rows, more_before, more_after


def message_page(session: Session, conversation_id: int, *, after: Position | None,
                 before: Position | None, limit: int
                 ) -> tuple[list[ConversationMessage], bool, bool]:
    """`(messages in order, more before, more after)`. Without a cursor: the last `limit`."""
    return ordered_page(session, ConversationMessage,
                        ConversationMessage.conversation_id == conversation_id,
                        after=after, before=before, limit=limit)


def source_counts(session: Session, visible: Collection[str]) -> dict[str, tuple[int, int]]:
    """`source -> (conversations, messages)` from the index, visible sources only."""
    if not visible:
        return {}
    rows = session.execute(select(
        Conversation.source, func.count(), func.coalesce(func.sum(Conversation.message_count), 0),
    ).where(_visible(Conversation.source, visible)).group_by(Conversation.source)).all()
    return {source: (int(n), int(m)) for source, n, m in rows}
