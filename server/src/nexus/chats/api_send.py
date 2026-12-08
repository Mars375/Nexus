"""Write routes of the native chat (ADR-027; plan lot 2 PR 2, N3 to N12, N15, N18, N19).

Same dependencies as the read router (humans only, `no-store`). Nothing here calls Hermes: a
message is written `queued` and waits for the worker of PR 3 (none yet: it becomes `failed`
`restart_not_sent` at the next start, N20). The order of the checks of a send is canonical (N3):
form, thread, raw text, key, masked text, replay, channel, profile, turn, capacity, rate, then
the confirmation of the masking, so Loïc never confirms a text refused afterwards.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from nexus.auth.deps import Authenticated
from nexus.chats import api, http, store
from nexus.chats import settings as chat_settings
from nexus.chats.models import ChatThread
from nexus.chats.schemas import ChatIn, ChatThreadOut
from nexus.clock import now
from nexus.config import Settings

log = logging.getLogger("nexus.chats")

SessionDep = http.SessionDep
ActorDep = http.ActorDep
# The agents each channel reaches (spec §3.2).
SERVED = {"hermes-gateway": frozenset({"helios"})}

router = APIRouter(prefix="/api", tags=["chats"], dependencies=[
    *Authenticated, Depends(http.human_chat_actor), Depends(http.no_store)])


def _channel_disabled() -> HTTPException:
    return http.refused(409, "channel_disabled",
                        "canal du chat éteint : ni nouvelle discussion ni envoi")


def _served(settings: Settings, thread: ChatThread) -> bool:
    """Read at every request (N12): switching the channel off refuses the next send."""
    return (chat_settings.gateway_enabled(settings)
            and thread.agent in SERVED.get(thread.channel, frozenset()))


def _refusal(refusal: store.Refusal) -> HTTPException:
    return http.refused(refusal.status, refusal.code, refusal.message, refusal.headers)


@router.post("/chats", status_code=201)
def create_chat(body: ChatIn, request: Request, session: SessionDep,
                actor: ActorDep) -> ChatThreadOut:
    """A new thread, without calling Hermes: its session is born with the first send."""
    if not chat_settings.gateway_enabled(request.app.state.settings):
        raise _channel_disabled()
    with http.db_errors("create"):
        thread = store.create_thread(session, actor, body.title)
    return api.thread_out(thread, now())
