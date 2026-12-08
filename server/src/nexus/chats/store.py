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
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from nexus.chats.models import TITLE_MAX, ChatThread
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


def _capacity() -> Refusal:
    return Refusal(409, "chat_capacity",
                   f"discussions : {CAPACITY} tours en cours au plus ; réessaie plus tard")


def _client_key_reused() -> Refusal:
    return Refusal(409, "client_key_reused",
                   "client_key : déjà utilisée pour un autre message de cette discussion")


def _rate_limited(oldest: datetime | None, at: datetime) -> Refusal:
    # Seconds until the oldest send of the window leaves it; at least one, whole seconds.
    left = 1 if oldest is None else math.ceil((oldest + RATE_WINDOW - at).total_seconds())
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
