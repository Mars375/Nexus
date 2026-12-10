"""Gesture routes of the native chat on an outgoing message (ADR-027; plan lot 2 PR 4, H2).

Same dependencies as the other routers (humans only, `no-store`). `retry` is the first one: it
only writes in the database, Hermes is never called, and nothing here sends a `prompt.submit`
(the worker takes the message `queued` at its next tick). The gestures that talk to Hermes come
with the next PRs of PR 4.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import SQLAlchemyError

from nexus.auth.deps import Authenticated
from nexus.chats import api, api_send, http, queries, store, turns
from nexus.chats.models import ChatMessage
from nexus.chats.schemas import ChatMessageOut
from nexus.clock import now

log = logging.getLogger("nexus.chats")

SessionDep = http.SessionDep
ActorDep = http.ActorDep

router = APIRouter(prefix="/api", tags=["chats"], dependencies=[
    *Authenticated, Depends(http.human_chat_actor), Depends(http.no_store)])


def _wrong_state():
    return http.refused(409, "wrong_state",
                        "message : ce geste n'est pas permis dans son état actuel")


def _superseded():
    return http.refused(409, "retry_superseded",
                        "message : un message plus récent a déjà été envoyé ; "
                        "écris-le de nouveau")


def _after_refusal(session, message_id: int) -> ChatMessageOut:
    """The guarded `UPDATE` matched nothing: read again what won, never before the write."""
    found = session.get(ChatMessage, message_id, populate_existing=True)
    if found is None:
        raise http.message_not_found()
    if found.direction != "out":
        raise _wrong_state()
    if found.state == "queued":  # a retry (the same click twice) came first: idempotent
        return api.message_out(found, now())
    if found.state == "failed" and not queries.is_latest_outgoing(
            session, found.thread_id, found.id):
        raise _superseded()
    raise _wrong_state()


@router.post("/chats/messages/{chat_msg_ref}/retry")
def retry_message(chat_msg_ref: str, request: Request, session: SessionDep,
                  actor: ActorDep) -> ChatMessageOut:
    """Requeue a `failed` message, the latest outgoing one of its thread (H2): same message,
    same key, same `submission_id`, a new bound of 60 s from now. A body is ignored. Again on a
    message already requeued: the same answer (idempotent). A retry counts in the 30 sends an
    hour."""
    message_id = http.parse_chat_message_ref(chat_msg_ref)
    if message_id is None:
        raise http.message_not_found()
    settings = request.app.state.settings
    retries = request.app.state.chat_retries
    with http.db_errors("retry"):
        found = queries.locate(session, message_id)
        if found is None:
            raise http.message_not_found()
        message, thread = found
        if not api_send.served(settings, thread):  # read at each request (N12)
            raise api_send.channel_disabled()
        api_send.check_profile(settings, thread)
        # What the answer says if reading it again fails once the retry is committed.
        requeued = api.message_out(message, now()).model_copy(
            update={"state": "queued", "state_code": None})
        try:
            with retries.hold():  # before the transaction: one counting write at a time
                at = turns.retry(session, message_id, retries)
                if at is not None:
                    retries.record(at)  # right after the `commit`, still under the lock
        except store.Refusal as refusal:
            raise api_send.http_refusal(refusal) from None
        if at is None:
            return _after_refusal(session, message_id)
    log.info("chat : message nx-chatmsg-%d réessayé par %s", message_id, actor)
    try:
        stored = session.get(ChatMessage, message_id, populate_existing=True)
    except SQLAlchemyError:  # committed: never an error after a durable change
        session.rollback()
        stored = None
    if stored is None:  # unreadable, or deleted with its thread right after the commit
        return requeued.model_copy(update={"measured_at": now()})
    return api.message_out(stored, now())
