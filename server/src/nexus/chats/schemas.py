"""Input and output models of the native chat API (ADR-027; plan lot 2 PR 2, N5, N15, N18, N22).

Inputs refuse an unknown field and a lone UTF-16 half (`InputModel`). The outgoing `text` is a
plain string without bound nor trim: its rules give their own codes (`compose`, N4), a Pydantic
bound would give the generic 422. Outputs never carry `hermes_session_id`, `hermes_profile`,
`transcript_cursor`, `admission_id`, `hermes_row_id` nor `client_key` (N22).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from nexus.chats.models import TITLE_MAX
from nexus.validation import InputModel

ClientKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
# Raw length only: a blank title becomes null once masked (`masking.mask_field`).
RawTitle = Annotated[str, StringConstraints(max_length=TITLE_MAX)]


class ChatIn(InputModel):
    agent: Literal["helios"]
    title: RawTitle | None = None


class ChatMessageIn(InputModel):
    text: str
    client_key: ClientKey
    confirm_redacted_sha256: Sha256 | None = None


class ChatDeleteIn(InputModel):
    confirm: Literal[True]


class ChatThreadOut(BaseModel):
    id: str
    channel: str
    agent: str
    title: str | None
    created_by: str
    created_at: datetime
    last_message_at: datetime
    message_count: int
    source: str
    measured_at: datetime


class ChatPage(BaseModel):
    chats: list[ChatThreadOut]
    next_cursor: str | None


class OutgoingStateOut(BaseModel):
    message: str
    state: str
    state_code: str | None


class ChatDetailOut(ChatThreadOut):
    current_outgoing: OutgoingStateOut | None
    pending_actions: list[str]


class ChatMessageOut(BaseModel):
    id: str
    thread: str
    direction: str
    author: str
    at: datetime
    body: str
    redacted: bool
    truncated: bool
    state: str
    state_code: str | None
    in_reply_to: str | None
    cursor: str
    source: str
    measured_at: datetime


class ChatMessagePage(BaseModel):
    thread: ChatThreadOut
    messages: list[ChatMessageOut]
    more_before: bool
    more_after: bool


class ChatHitOut(BaseModel):
    message: str
    thread: str
    thread_title: str | None
    snippet: str
    at: datetime
    author: str
    direction: str
    rank: float
    thread_cursor: str
    source: str
    measured_at: datetime


class ChatSearchPage(BaseModel):
    hits: list[ChatHitOut]


class ChatPlaceOut(BaseModel):
    """Where a message sits (no body); `state`, `state_code`, `actions` for an outgoing one."""

    message: str
    thread: str
    thread_cursor: str
    direction: str
    state: str | None
    state_code: str | None
    actions: list[str] | None
    source: str
    measured_at: datetime


class ChannelOut(BaseModel):
    channel: str
    agents: list[str]
    enabled: bool
    state: str
    code: str | None
    last_check_at: datetime | None
    source: str
    measured_at: datetime


class ChannelPage(BaseModel):
    channels: list[ChannelOut]
