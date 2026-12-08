"""A task born from an indexed message (ADR-025 D12, PR 7 T4, T5).

Nothing of the message is copied (C12): agents read the tasks, so Loïc writes the title, the
objective and the next action himself. The task keeps the message's stable reference
(`origin_message_ref`, set here once and never updatable) and the index key
(`origin_message_id`, set to NULL by the database when the message leaves the index).
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Literal

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from nexus.chats.models import ChatMessage
from nexus.conversations import queries, refs
from nexus.models import Task
from nexus.tasks import service
from nexus.tasks.api import Text, Title
from nexus.tasks.rules import RuleViolation
from nexus.validation import InputModel


class MessageTaskIn(InputModel):
    """Four fields exactly: the task is born in `backlog`, without an agent (T4)."""

    title: Title
    objective: Text
    next_action: str | None = None
    priority: Literal["low", "normal", "high", "critical"] = "normal"


class MessageGone(LookupError):
    """The message is not in the index, or its source is hidden (O3); for the native chat, the
    message (or its thread) does not exist (anymore)."""


def create_from_message(session: Session, message_id: int, body: MessageTaskIn, actor: str,
                        *, visible: Collection[str]) -> Task:
    """Create the task in the caller's transaction; the caller commits."""
    located = queries.locate_message(session, message_id, visible)
    if located is None:
        raise MessageGone
    message, conversation = located
    ref = refs.message_ref(conversation.source, conversation.external_id, message.external_id)
    if ref is None:
        raise RuleViolation("message_ref_invalid",
                            "ce message n'a pas de référence stable : tâche non créée")
    # One write: the columns go through `data`, so no UPDATE nor version bump after the flush.
    # `human_owner` is the human who asked (the route is human-only), as TaskCreate defaults it.
    data = body.model_dump() | {"human_owner": actor, "origin": ref, "origin_message_ref": ref,
                                "origin_message_id": message.id}
    return service.create_task(session, data, actor)


def create_from_chat_message(session: Session, message_id: int, body: MessageTaskIn,
                             actor: str) -> Task:
    """A task born from a native message (ADR-027; plan lot 2 PR 2, N19), in the caller's
    transaction; the caller commits. Any message is admitted, whatever its direction or state.

    `origin` and `origin_message_ref` get `nx-chatmsg-<n>`, a stable reference; the index key
    (`origin_message_id`) stays null. The message is read again after the task's flush (the
    first write, which takes the lock): a thread deleted in between leaves no task.
    """
    if session.get(ChatMessage, message_id) is None:
        raise MessageGone
    ref = refs.chat_message_ref(message_id)
    if ref is None:
        raise MessageGone
    data = body.model_dump() | {"human_owner": actor, "origin": ref, "origin_message_ref": ref}
    task = service.create_task(session, data, actor)
    if not session.scalar(select(exists().where(ChatMessage.id == message_id))):
        session.rollback()
        raise MessageGone
    return task
