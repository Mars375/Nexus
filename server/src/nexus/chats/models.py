"""Tables of the native chat (ADR-027, spec lot 2 §6.1; DATA-MODEL §2.7, §2.8).

Unlike `nexus.conversations.models`, these rows are the truth: they live in `nexus.db`, are
never purged and are **kept** by every backup copy. The FTS5 table `chat_fts` and its shadow
tables are created by migration 0012 in raw SQL; they are not in `Base.metadata`, and
`nexus.fts_tables.include_object` hides them from `compare_metadata`.

The database holds the closed lists, the shape of each direction (M4), the immutable body (M6)
and "one outgoing message in progress per thread" (the partial unique index, M10). Patterns
(`client_key`, `admission_id`, `hermes_session_id`) are checked by the code of the later PRs.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from nexus import fts_tables
from nexus.conversations import refs
from nexus.db import AwareDateTime, Base

CHANNELS = ("hermes-gateway",)
DIRECTIONS = ("out", "in")
STATES = (
    "queued", "submitting", "admitted", "answered", "failed", "failed_after_submit",
    "unknown", "cancelled", "lost", "abandoned", "received",
)
# An outgoing message in one of these states holds its thread (M10).
PENDING = ("queued", "submitting", "admitted", "unknown")
FINAL = tuple(s for s in STATES if s not in PENDING)
BODY_MAX = 16000
TITLE_MAX = 200
CURSOR_MAX = 512
FTS_TABLE = fts_tables.CHAT_FTS
FTS_TABLES = fts_tables.shadow_set(FTS_TABLE)


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# The WHERE clause of the partial index, the same text in migration 0012 (checked by a test).
PENDING_WHERE = f"direction = 'out' AND state IN ({_in_list(PENDING)})"
# M4: an incoming message never holds the thread; an outgoing one is deduplicated by its key,
# answers nothing and is never cut (its body is what was sent).
DIRECTION_SHAPE = (
    "(direction = 'in' AND state = 'received' AND client_key IS NULL AND admission_id IS NULL)"
    " OR (direction = 'out' AND state <> 'received' AND client_key IS NOT NULL"
    " AND in_reply_to IS NULL AND truncated = 0)"
)


class ChatThread(Base):
    """One native discussion (`nx-chat-<n>`, AUTOINCREMENT: never handed out again)."""

    __tablename__ = "chat_threads"
    __table_args__ = (
        UniqueConstraint("hermes_session_id", name="uq_chat_threads_hermes_session_id"),
        Index("ix_chat_threads_last_message_at", "last_message_at", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No CHECK on channel, agent, created_by (M5): these lists will grow.
    channel: Mapped[str] = mapped_column(String(32))
    agent: Mapped[str] = mapped_column(String(32))
    title: Mapped[str | None] = mapped_column(String(TITLE_MAX))
    created_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(AwareDateTime)
    # Set to `created_at` at creation (M3): a new empty thread stays at the top of the list.
    last_message_at: Mapped[datetime] = mapped_column(AwareDateTime)
    message_count: Mapped[int] = mapped_column(Integer)
    # Checked by the code (rule P7); never served by the API.
    hermes_session_id: Mapped[str | None] = mapped_column(String(128))
    # Set on the first message sent.
    hermes_profile: Mapped[str | None] = mapped_column(String(64))
    # Never served by the API.
    transcript_cursor: Mapped[str | None] = mapped_column(String(CURSOR_MAX))

    @property
    def ref(self) -> str:
        return f"nx-chat-{self.id}"


class ChatMessage(Base):
    """One message of a native discussion. `nx-chatmsg-<n>` is a stable reference (M11).

    `body` is masked text, 1 to 16 000 characters without NUL, never rewritten (a trigger of
    0012 refuses it, M6). `author` is the token's actor for an outgoing message (M7). `at` is the
    displayed instant and the order of the thread; `created_at` the instant Nexus wrote it (M8).
    """

    __tablename__ = "chat_messages"
    __table_args__ = (
        UniqueConstraint("thread_id", "client_key",
                         name="uq_chat_messages_thread_id_client_key"),
        UniqueConstraint("thread_id", "hermes_row_id",
                         name="uq_chat_messages_thread_id_hermes_row_id"),
        CheckConstraint(f"direction IN ({_in_list(DIRECTIONS)})",
                        name="ck_chat_messages_direction"),
        CheckConstraint(f"state IN ({_in_list(STATES)})", name="ck_chat_messages_state"),
        CheckConstraint(
            f"length(body) BETWEEN 1 AND {BODY_MAX} AND instr(body, char(0)) = 0",
            name="ck_chat_messages_body",
        ),
        CheckConstraint(DIRECTION_SHAPE, name="ck_chat_messages_direction_shape"),
        CheckConstraint("client_key IS NULL OR length(client_key) BETWEEN 8 AND 64",
                        name="ck_chat_messages_client_key"),
        CheckConstraint("admission_id IS NULL OR length(admission_id) BETWEEN 1 AND 128",
                        name="ck_chat_messages_admission_id"),
        Index("ix_chat_messages_thread_id_at", "thread_id", "at", "id"),
        Index("ix_chat_messages_in_reply_to", "in_reply_to"),
        Index("uq_chat_messages_one_pending", "thread_id", unique=True,
              sqlite_where=text(PENDING_WHERE)),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("chat_threads.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String(8))
    author: Mapped[str] = mapped_column(String(32))
    at: Mapped[datetime] = mapped_column(AwareDateTime)
    body: Mapped[str] = mapped_column(Text)
    redacted: Mapped[bool] = mapped_column(Boolean)
    truncated: Mapped[bool] = mapped_column(Boolean)
    state: Mapped[str] = mapped_column(String(24))
    state_code: Mapped[str | None] = mapped_column(String(32))
    client_key: Mapped[str | None] = mapped_column(String(64))
    in_reply_to: Mapped[int | None] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="SET NULL")
    )
    admission_id: Mapped[str | None] = mapped_column(String(128))
    hermes_row_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime)
    submitted_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    admitted_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    settled_at: Mapped[datetime | None] = mapped_column(AwareDateTime)

    @property
    def ref(self) -> str | None:
        return refs.chat_message_ref(self.id)
