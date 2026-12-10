"""Gesture routes of the native chat on an outgoing message (ADR-027; plan lot 2 PR 4, H2).

Same dependencies as the other routers (humans only, `no-store`). `retry` only writes in the
database, Hermes is never called, and nothing here sends a `prompt.submit` (the worker takes the
message `queued` at its next tick). `readback` (PR 4b) is `async`: it reads in a thread, hands
the gesture to the chat worker (`ChatWorker.gesture`, H8) and answers what the gesture validated,
built from the committed state: never a failure once something is committed. The other gestures
that talk to Hermes come with the next PR of PR 4.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nexus.auth.deps import Authenticated
from nexus.chats import api, api_send, gesture_runner, gestures, http, queries, states, store, turns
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


def _snapshot(factory: sessionmaker[Session], message_id: int, settings
              ) -> tuple[ChatMessageOut, bool, bool, bool] | None:
    """In a thread, on a fresh session: the message as served, whether it is an outgoing one
    that is `unknown` with a code of the readback, and whether its thread is served by the
    channel; None when it does not exist."""
    with http.db_errors("readback"), factory() as session:
        found = queries.locate(session, message_id)
        if found is None:
            return None
        message, thread = found
        out = api.message_out(message, now())
        outgoing = message.direction == "out"
        readable = (outgoing and message.state == "unknown"
                    and message.state_code in states.READBACK_CODES)
        done = outgoing and message.state in gestures.IDEMPOTENT
        return out, readable, done, api_send.served(settings, thread)


def _committed(factory: sessionmaker[Session], message_id: int, outcome: gesture_runner.Outcome,
               before: ChatMessageOut) -> ChatMessageOut:
    """In a thread: the message as stored now. A durable change is never answered with a
    failure: a row deleted since, or a database that cannot be read, gives the snapshot of
    before with the state the gesture validated."""
    try:
        with factory() as session:
            stored = session.get(ChatMessage, message_id, populate_existing=True)
            if stored is not None:
                return api.message_out(stored, now())
    except SQLAlchemyError:
        pass
    return before.model_copy(update={"state": outcome.state, "state_code": outcome.code,
                                     "measured_at": now()})


@router.post("/chats/messages/{chat_msg_ref}/readback")
async def readback_message(chat_msg_ref: str, request: Request, response: Response,
                           actor: ActorDep) -> ChatMessageOut:
    """Read an `unknown` message again (H7): settled, recoded or its wait resumed; 200, or 202
    when the worker stopped right after the change (the wait resumes at the next start).
    Refusals in order: 404, the idempotent 200 (`admitted`, `answered`, `failed_after_submit`,
    `cancelled`), 409 `wrong_state`, 409 `channel_disabled`, then the gesture. A body is
    ignored."""
    message_id = http.parse_chat_message_ref(chat_msg_ref)
    if message_id is None:
        raise http.message_not_found()
    factory = request.app.state.sessionmaker
    settings = request.app.state.settings
    seen = await asyncio.to_thread(_snapshot, factory, message_id, settings)
    if seen is None:
        raise http.message_not_found()
    before, readable, done, served = seen
    if done:
        return before
    if not readable:
        raise _wrong_state()
    worker = request.app.state.chat_worker
    if not served or worker is None:  # read at each request (N12)
        raise api_send.channel_disabled()
    try:
        with http.db_errors("readback"):
            outcome = await worker.gesture(message_id, "readback")
    except gesture_runner.GestureError as error:
        raise http.refused(error.status, error.code, error.message) from None
    if outcome.wrote:
        log.info("chat : message nx-chatmsg-%d relu par %s (%s)", message_id, actor,
                 outcome.state)
    response.status_code = outcome.status
    return await asyncio.to_thread(_committed, factory, message_id, outcome, before)
