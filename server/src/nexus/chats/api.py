"""Read routes of the native chat (ADR-027; plan lot 2 PR 2, N1, N12, N13, N14, N17, N22).

Humans only, `no-store`, fixed words (see `chats.http`). The reads work whatever the channel:
what was written is the truth, and Loïc reads it again after switching the channel off (N12).
Only `chat-channels` calls Hermes, through `attach` alone, at most once a minute (G12).

Fixed paths are declared before `{chat_ref}`: `search` and `messages` are not references.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from nexus.auth.deps import Authenticated
from nexus.chats import http, queries, states
from nexus.chats import settings as chat_settings
from nexus.chats.models import ChatMessage, ChatThread
from nexus.chats.schemas import (
    ChannelOut,
    ChannelPage,
    ChatDetailOut,
    ChatHitOut,
    ChatMessageOut,
    ChatMessagePage,
    ChatPage,
    ChatPlaceOut,
    ChatSearchPage,
    ChatThreadOut,
    OutgoingStateOut,
)
from nexus.clock import now
from nexus.conversations import queries as conv_queries
from nexus.conversations import refs
from nexus.conversations import search as conv_search

SessionDep = http.SessionDep
Cursor = Annotated[str | None, Query()]

router = APIRouter(prefix="/api", tags=["chats"], dependencies=[
    *Authenticated, Depends(http.human_chat_actor), Depends(http.no_store)])


def thread_out(thread: ChatThread, measured_at: datetime) -> ChatThreadOut:
    return ChatThreadOut(
        id=thread.ref, channel=thread.channel, agent=thread.agent, title=thread.title,
        created_by=thread.created_by, created_at=thread.created_at,
        last_message_at=thread.last_message_at, message_count=thread.message_count,
        source=http.SOURCE, measured_at=measured_at)


def message_out(message: ChatMessage, measured_at: datetime) -> ChatMessageOut:
    return ChatMessageOut(
        id=message.ref, thread=f"nx-chat-{message.thread_id}", direction=message.direction,
        author=message.author, at=message.at, body=message.body, redacted=message.redacted,
        truncated=message.truncated, state=message.state, state_code=message.state_code,
        in_reply_to=refs.chat_message_ref(message.in_reply_to)
        if message.in_reply_to is not None else None,
        cursor=conv_queries.Position(message.at.astimezone(UTC), message.id).encode("m1"),
        source=http.SOURCE, measured_at=measured_at)


def thread_cursor(at: datetime, message_id: int) -> str:
    # Integer ids: nothing sits between (at, id - 1) and (at, id), so `after` starts here.
    return conv_queries.Position(at.astimezone(UTC), message_id - 1).encode("m1")


def position(raw: str | None, kind: str, name: str) -> conv_queries.Position | None:
    if raw is None:
        return None
    try:
        return conv_queries.Position.decode(raw, kind)
    except conv_queries.InvalidCursor:
        raise http.refused(422, "invalid_cursor",
                           f"{name} : curseur invalide (jamais recopié)") from None


def load_thread(session, chat_ref: str) -> ChatThread:
    thread_id = http.parse_chat_ref(chat_ref)
    found = None if thread_id is None else queries.get_thread(session, thread_id)
    if found is None:
        raise http.thread_not_found()
    return found


@router.get("/chats")
def list_chats(session: SessionDep, before: Cursor = None,
               limit: Annotated[int, Query(ge=1, le=100)] = 50) -> ChatPage:
    """Newest first; `before` is the `next_cursor` of the previous page, nothing else."""
    start = position(before, "c1", "before")
    with http.db_errors("list"):
        rows, following = queries.list_page(session, before=start, limit=limit)
    read_at = now()
    return ChatPage(chats=[thread_out(t, read_at) for t in rows],
                    next_cursor=following.encode("c1") if following else None)


@router.get("/chats/search")
def search_chats(session: SessionDep, q: Annotated[str, Query(min_length=1, max_length=200)],
                 limit: Annotated[int, Query(ge=1, le=50)] = 20) -> ChatSearchPage:
    try:
        match = conv_search.build_match(q)
    except conv_search.QueryRefused as refused:
        raise http.refused(422, refused.code, refused.message) from None
    with http.db_errors("search"):
        found = queries.search(session, match, limit=limit)
    read_at = now()
    return ChatSearchPage(hits=[ChatHitOut(
        message=f"nx-chatmsg-{h.id}", thread=f"nx-chat-{h.thread_id}", thread_title=h.title,
        snippet=h.snippet, at=h.at, author=h.author, direction=h.direction, rank=h.score,
        thread_cursor=thread_cursor(h.at, h.id), source=http.SOURCE, measured_at=read_at,
    ) for h in found])


@router.get("/chats/messages/{chat_msg_ref}")
def read_message_place(chat_msg_ref: str, session: SessionDep) -> ChatPlaceOut:
    """Where a message sits, without its body; its state and gestures when outgoing."""
    message_id = http.parse_chat_message_ref(chat_msg_ref)
    with http.db_errors("place"):
        found = None if message_id is None else queries.locate(session, message_id)
    if found is None:
        raise http.message_not_found()
    message, thread = found
    outgoing = message.direction == "out"
    latest = True
    if outgoing and message.state == "failed":  # only a retry depends on it (H10)
        with http.db_errors("place"):
            latest = queries.is_latest_outgoing(session, thread.id, message.id)
    return ChatPlaceOut(
        message=message.ref, thread=thread.ref,
        thread_cursor=thread_cursor(message.at, message.id), direction=message.direction,
        state=message.state if outgoing else None,
        state_code=message.state_code if outgoing else None,
        actions=states.served(message.state, message.state_code, latest=latest)
        if outgoing else None,
        source=http.SOURCE, measured_at=now())


@router.get("/chats/{chat_ref}")
def read_chat(chat_ref: str, session: SessionDep) -> ChatDetailOut:
    with http.db_errors("detail"):
        thread = load_thread(session, chat_ref)
        current = queries.current_outgoing(session, thread.id)
    read_at = now()
    return ChatDetailOut(
        **thread_out(thread, read_at).model_dump(),
        current_outgoing=None if current is None else OutgoingStateOut(
            message=current.ref, state=current.state, state_code=current.state_code),
        pending_actions=[] if current is None else states.served(current.state,
                                                                current.state_code))


@router.get("/chats/{chat_ref}/messages")
def read_messages(chat_ref: str, session: SessionDep, after: Cursor = None,
                  before: Cursor = None, limit: Annotated[int, Query(ge=1, le=200)] = 100,
                  ) -> ChatMessagePage:
    """Oldest first in the page. Without a cursor, the last `limit` messages; `before` climbs
    back, `after` follows what arrives."""
    if after is not None and before is not None:
        raise http.refused(422, "cursor_conflict", "after et before : un seul des deux")
    start, end = position(after, "m1", "after"), position(before, "m1", "before")
    with http.db_errors("messages"):
        thread = load_thread(session, chat_ref)
        rows, more_before, more_after = queries.message_page(
            session, thread.id, after=start, before=end, limit=limit)
    read_at = now()
    return ChatMessagePage(thread=thread_out(thread, read_at),
                           messages=[message_out(m, read_at) for m in rows],
                           more_before=more_before, more_after=more_after)


def channel_view(request: Request) -> ChannelOut:
    """The `hermes-gateway` channel: off from the settings (N14), else checked by `attach` (G12).
    Never a URL, port, ticket, path nor profile."""
    settings = request.app.state.settings
    checked = None
    if chat_settings.gateway_enabled(settings):
        checked = request.app.state.chat_channel.read(settings)
        enabled, state, code = True, "pending", None
    elif settings.chats.hermes_gateway:
        enabled, state, code = False, "disabled", "hermes_bin_missing"
    else:
        enabled, state, code = False, "disabled", "channel_off"
    if checked is not None:
        return ChannelOut(channel="hermes-gateway", agents=["helios"], enabled=True,
                          state=checked.state, code=checked.code,
                          last_check_at=checked.last_check_at, source="hermes-gateway",
                          measured_at=now())
    return ChannelOut(channel="hermes-gateway", agents=["helios"], enabled=enabled, state=state,
                      code=code, last_check_at=None, source="nexus.settings", measured_at=now())


@router.get("/chat-channels")
def read_channels(request: Request) -> ChannelPage:
    return ChannelPage(channels=[channel_view(request)])

