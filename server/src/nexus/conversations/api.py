"""API of the conversation index (ADR-025): list, detail, thread, search, sources (PR 4), the
place of a message and a task born from a message (PR 7, D12).

Every route needs a token (ADR-020) **and** a human actor (D11, C10): the router dependency
refuses an agent with 403 `human_only` before any validation or read, so an agent learns
nothing, not even whether a handle exists. One exception to the order, not to the refusal: a
malformed JSON body on the POST is decoded, and refused with 422 `json_invalid`, by FastAPI
before the dependencies run (nothing is read, nothing echoed). Every successful answer carries
`Cache-Control: no-store` (O11; an error builds its own answer, with fixed words only): a
message body kept in a browser or WebView cache would outlive the purge. Nothing is masked
here: everything returned was masked at ingestion. No received value (query, cursor, handle,
workspace) is ever echoed back, in an answer or a log. A database error is caught in the route
and logged with fixed words only (O9): an uncaught one would be traced with its SQL and its
bound parameters, the match string derived from `q` among them.

Provenance (O1): `source` is the system the conversation was read from (`claude-code`, `codex`),
`measured_at` its last successful reading; a message and a hit take those of their
conversation, as `nodes.py` does for Tailscale.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from nexus import permissions
from nexus.auth.deps import Authenticated, authenticated_actor, get_session
from nexus.clock import now
from nexus.conversations import passes, queries, refs, search, sources_view, to_task
from nexus.conversations.models import Conversation, ConversationMessage
from nexus.tasks import api as tasks_api

log = logging.getLogger("nexus.conversations")

Source = Literal["claude-code", "codex", "hermes"]
SessionDep = Annotated[Session, Depends(get_session)]
Cursor = Annotated[str | None, Query()]
_NOT_FOUND = {"code": "not_found", "message": "conversation introuvable"}
_MESSAGE_NOT_FOUND = {"code": "not_found", "message": "message introuvable"}


def human_actor(actor: Annotated[str, Depends(authenticated_actor)]) -> str:
    permissions.check_conversations(actor)
    return actor


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api", tags=["conversations"], dependencies=[
    *Authenticated, Depends(human_actor), Depends(no_store)])


class ConversationOut(BaseModel):
    id: str
    external_ref: str
    source: str
    channel: str | None
    title: str | None
    workspace: str | None
    git_branch: str | None
    started_at: datetime | None
    last_message_at: datetime | None
    message_count: int
    missing_since: datetime | None
    measured_at: datetime


class ConversationPage(BaseModel):
    conversations: list[ConversationOut]
    next_cursor: str | None


class MessageOut(BaseModel):
    id: str
    conversation: str
    role: str
    author: str
    at: datetime
    body: str
    truncated: bool
    redacted: bool
    model: str | None
    cursor: str
    # Stable reference at the source (`refs.message_ref`), null when its shape breaks the rule.
    external_ref: str | None
    source: str
    measured_at: datetime


class MessagePlaceOut(BaseModel):
    """Where a message sits in its thread (PR 7 T9): handles and a cursor, never a body."""

    message: str
    conversation: str
    thread_cursor: str
    external_ref: str | None
    source: str
    measured_at: datetime


class MessagePage(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
    more_before: bool
    more_after: bool


class SearchHitOut(BaseModel):
    message: str
    conversation: str
    conversation_title: str | None
    snippet: str
    at: datetime
    author: str
    role: str
    rank: float
    thread_cursor: str
    source: str
    measured_at: datetime


class SearchPage(BaseModel):
    hits: list[SearchHitOut]


class SourceOut(BaseModel):
    source: str
    enabled: bool
    state: str
    code: str | None
    message: str | None
    last_pass_at: datetime | None
    files_read: int
    messages_written: int
    bytes_read: int
    lines_judged: int
    codes: dict[str, int]
    conversations: int
    messages: int
    measured_at: datetime


class SourcesPage(BaseModel):
    sources: list[SourceOut]
    window_days: int
    retention_days: int
    poll_seconds: int
    measured_at: datetime


@contextmanager
def index_errors(route: str) -> Iterator[None]:
    """A database error becomes a fixed answer and one fixed log line (O9)."""
    try:
        yield
    except SQLAlchemyError as exc:
        code = passes.db_code(exc)
        orig = getattr(exc, "orig", None)
        name = getattr(orig, "sqlite_errorname", None) or type(orig or exc).__name__
        log.warning("conversations api : %s (%s, %s)", route, code, name)
        if code == "db_busy":
            raise HTTPException(503, {
                "code": "index_busy",
                "message": "index des conversations occupé : réessaie dans un instant",
            }, headers={"Retry-After": "1"}) from None
        raise HTTPException(500, {
            "code": "index_error", "message": "index des conversations illisible",
        }) from None


def _visible(request: Request) -> frozenset[str]:
    # Read at request time: removing a setting hides the source at once (O3).
    return sources_view.visible(request.app.state.conversations.settings)


def _position(raw: str | None, kind: str, name: str) -> queries.Position | None:
    if raw is None:
        return None
    try:
        return queries.Position.decode(raw, kind)
    except queries.InvalidCursor:
        raise HTTPException(422, {
            "code": "invalid_cursor", "message": f"{name} : curseur invalide (jamais recopié)",
        }) from None


def conversation_out(c: Conversation) -> ConversationOut:
    return ConversationOut(
        id=c.ref, external_ref=refs.session_ref(c.source, c.external_id), source=c.source,
        channel=c.channel, title=c.title,
        workspace=c.workspace, git_branch=c.git_branch, started_at=c.started_at,
        last_message_at=c.last_message_at, message_count=c.message_count,
        missing_since=c.missing_since, measured_at=c.measured_at)


def message_out(m: ConversationMessage, c: Conversation) -> MessageOut:
    return MessageOut(
        id=m.ref, conversation=c.ref, role=m.role, author=m.author, at=m.at, body=m.body,
        truncated=m.truncated, redacted=m.redacted, model=m.model,
        cursor=queries.Position(m.at.astimezone(UTC), m.id).encode("m1"),
        external_ref=refs.message_ref(c.source, c.external_id, m.external_id), source=c.source,
        measured_at=c.measured_at)


def thread_cursor(at: datetime, message_id: int) -> str:
    # Integer ids: nothing sits between (at, id - 1) and (at, id), so `after` starts here.
    return queries.Position(at.astimezone(UTC), message_id - 1).encode("m1")


@router.get("/conversations")
def list_conversations(
    request: Request, session: SessionDep, source: Source | None = None,
    workspace: Annotated[str | None, Query(min_length=1, max_length=500)] = None,
    before: Cursor = None, limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ConversationPage:
    """Newest first; `before` is the `next_cursor` of the previous page, nothing else."""
    position = _position(before, "c1", "before")
    with index_errors("list"):
        rows, following = queries.list_page(session, visible=_visible(request), source=source,
                                            workspace=workspace, before=position, limit=limit)
    return ConversationPage(conversations=[conversation_out(c) for c in rows],
                            next_cursor=following.encode("c1") if following else None)


# Declared before `/conversations/{conv_ref}`: `search` is not a handle.
@router.get("/conversations/search")
def search_messages(
    request: Request, session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    source: Source | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SearchPage:
    try:
        match = search.build_match(q)
    except search.QueryRefused as refused:
        raise HTTPException(422, {"code": refused.code, "message": refused.message}) from None
    with index_errors("search"):
        found = search.run(session, match, visible=_visible(request), source=source,
                           limit=limit)
    return SearchPage(hits=[SearchHitOut(
        message=f"nx-msg-{h.id}", conversation=f"nx-conv-{h.conversation_id}",
        conversation_title=h.title, snippet=h.snippet, at=h.at, author=h.author, role=h.role,
        rank=h.score, source=h.source, measured_at=h.measured_at,
        thread_cursor=thread_cursor(h.at, h.id),
    ) for h in found])


def locate(session: Session, request: Request, msg_ref: str
           ) -> tuple[ConversationMessage, Conversation]:
    """The message named by `msg_ref` and its conversation; one 404 for every absence."""
    message_id = queries.parse_message_ref(msg_ref)
    found = None if message_id is None else queries.locate_message(
        session, message_id, _visible(request))
    if found is None:
        raise HTTPException(404, _MESSAGE_NOT_FOUND)
    return found


# Declared before `/conversations/{conv_ref}…`: `/conversations/messages/messages` matches both.
@router.get("/conversations/messages/{msg_ref}")
def read_message_place(msg_ref: str, request: Request, session: SessionDep) -> MessagePlaceOut:
    with index_errors("place"):
        message, conversation = locate(session, request, msg_ref)
    return MessagePlaceOut(
        message=message.ref, conversation=conversation.ref,
        thread_cursor=thread_cursor(message.at, message.id),
        external_ref=refs.message_ref(conversation.source, conversation.external_id,
                                      message.external_id),
        source=conversation.source, measured_at=conversation.measured_at)


@router.post("/conversations/messages/{msg_ref}/tasks", status_code=201)
def create_task_from_message(
    msg_ref: str, body: to_task.MessageTaskIn, request: Request, session: SessionDep,
    actor: Annotated[str, Depends(human_actor)],
) -> tasks_api.TaskOut:
    """A task born from a message (PR 7): nothing of the message is copied (C12)."""
    message_id = queries.parse_message_ref(msg_ref)
    if message_id is None:
        raise HTTPException(404, _MESSAGE_NOT_FOUND)
    with index_errors("to_task"):
        try:
            task = to_task.create_from_message(session, message_id, body, actor,
                                               visible=_visible(request))
            tasks_api.commit(session)
        except to_task.MessageGone:
            raise HTTPException(404, _MESSAGE_NOT_FOUND) from None
        except IntegrityError as exc:
            session.rollback()
            if "FOREIGN KEY" not in str(exc.orig):
                raise
            # The message was purged between the read and the INSERT (T8).
            raise HTTPException(404, _MESSAGE_NOT_FOUND) from None
        return tasks_api.to_out(session, task)


def _conversation(session: Session, request: Request, conv_ref: str) -> Conversation:
    conversation_id = queries.parse_ref(conv_ref)
    if conversation_id is None:
        raise HTTPException(404, _NOT_FOUND)
    found = queries.get_conversation(session, conversation_id, _visible(request))
    if found is None:
        raise HTTPException(404, _NOT_FOUND)
    return found


@router.get("/conversations/{conv_ref}")
def read_conversation(conv_ref: str, request: Request, session: SessionDep) -> ConversationOut:
    with index_errors("detail"):
        return conversation_out(_conversation(session, request, conv_ref))


@router.get("/conversations/{conv_ref}/messages")
def read_messages(
    conv_ref: str, request: Request, session: SessionDep, after: Cursor = None,
    before: Cursor = None, limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> MessagePage:
    """Oldest first in the page. Without a cursor, the last `limit` messages; `before` climbs
    back, `after` follows what arrives. A message ingested later with an older `at` is not
    seen by `after`: `message_count` tells the view to reload."""
    if after is not None and before is not None:
        raise HTTPException(422, {"code": "cursor_conflict",
                                  "message": "after et before : un seul des deux"})
    start, end = _position(after, "m1", "after"), _position(before, "m1", "before")
    with index_errors("messages"):
        conversation = _conversation(session, request, conv_ref)
        # A purge between these two reads gives this conversation with no message, then a 404.
        rows, more_before, more_after = queries.message_page(
            session, conversation.id, after=start, before=end, limit=limit)
    return MessagePage(conversation=conversation_out(conversation),
                       messages=[message_out(m, conversation) for m in rows],
                       more_before=more_before, more_after=more_after)


@router.get("/conversation-sources")
def read_sources(request: Request, session: SessionDep) -> SourcesPage:
    conversations = request.app.state.conversations
    settings, visible = conversations.settings, _visible(request)
    with index_errors("sources"):
        counts = queries.source_counts(session, visible)
    read_at = now()
    # One assignment per source at the end of a pass: a copy is never read mid-write.
    status = dict(conversations.state.status)
    return SourcesPage(
        sources=[SourceOut(**s) for s in sources_view.view(settings, status, counts, read_at)],
        window_days=settings.conv_since_days, retention_days=settings.conv_retention_days,
        poll_seconds=settings.conv_poll_seconds, measured_at=read_at)
