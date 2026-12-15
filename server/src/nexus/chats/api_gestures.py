"""Gesture routes of the native chat on an outgoing message (ADR-027; plan lot 2 PR 4, H2).

Same dependencies as the other routers (humans only, `no-store`). `retry` only writes in the
database, Hermes is never called, and nothing here sends a `prompt.submit` (the worker takes the
message `queued` at its next tick). `readback` (PR 4b), `stop` and `resolve-lost` (PR 4c) are
`async`: they read in a thread, hand the gesture to the chat worker (`ChatWorker.gesture`, H8)
and answer what the gesture validated, built from the committed state: never a failure once
something is committed.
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


# What each gesture that talks to Hermes says in the journal (H15): fixed words only.
LOGGED = {"readback": "relu", "stop": "arrêt demandé", "resolve_lost": "tour perdu clos"}


def _snapshot(factory: sessionmaker[Session], message_id: int, settings, kind: str
              ) -> tuple[ChatMessageOut, bool, bool, bool] | None:
    """In a thread, on a fresh session: the message as served, whether it is an outgoing one in a
    state this gesture serves, whether it is already in a state the gesture answers as it is
    (idempotent), and whether its thread is served by the channel; None when it does not
    exist."""
    with http.db_errors(kind), factory() as session:
        found = queries.locate(session, message_id)
        if found is None:
            return None
        message, thread = found
        out = api.message_out(message, now())
        outgoing = message.direction == "out"
        readable = outgoing and kind in states.actions_for(message.state, message.state_code)
        done = outgoing and message.state in gestures.DONE[kind]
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


async def _gesture(kind: str, chat_msg_ref: str, request: Request, response: Response,
                   actor: str) -> ChatMessageOut:
    """The refusals in order: 404, the idempotent 200, 409 `wrong_state`, 409
    `channel_disabled`, then the gesture, whose answer is what it validated (200, or 202 when a
    frame with effect or a stop leaves the state not whole)."""
    message_id = http.parse_chat_message_ref(chat_msg_ref)
    if message_id is None:
        raise http.message_not_found()
    factory = request.app.state.sessionmaker
    settings = request.app.state.settings
    seen = await asyncio.to_thread(_snapshot, factory, message_id, settings, kind)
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
        with http.db_errors(kind):
            outcome = await worker.gesture(message_id, kind)
    except gesture_runner.GestureError as error:
        raise http.refused(error.status, error.code, error.message) from None
    if outcome.wrote or outcome.asked:
        log.info("chat : message nx-chatmsg-%d %s par %s (%s)", message_id, LOGGED[kind],
                 actor, outcome.state)
    response.status_code = outcome.status
    return await asyncio.to_thread(_committed, factory, message_id, outcome, before)


@router.post("/chats/messages/{chat_msg_ref}/readback")
async def readback_message(chat_msg_ref: str, request: Request, response: Response,
                           actor: ActorDep) -> ChatMessageOut:
    """Read an `unknown` message again (H7): settled, recoded or its wait resumed; 200, or 202
    when the worker stopped right after the change (the wait resumes at the next start). A body
    is ignored."""
    return await _gesture("readback", chat_msg_ref, request, response, actor)


@router.post("/chats/messages/{chat_msg_ref}/stop")
async def stop_message(chat_msg_ref: str, request: Request, response: Response,
                       actor: ActorDep) -> ChatMessageOut:
    """Stop the turn of an `admitted` or `unknown` `reply_timeout` message (H12): the interruption
    of its generation only. 202 with the state as re-read (an `admitted` message is settled by its
    wait, never by this route); 200 when the end was written here; 409 `turn_not_started` when
    the turn has not begun. A body is ignored."""
    return await _gesture("stop", chat_msg_ref, request, response, actor)


@router.post("/chats/messages/{chat_msg_ref}/resolve-lost")
async def resolve_lost_message(chat_msg_ref: str, request: Request, response: Response,
                               actor: ActorDep) -> ChatMessageOut:
    """Close a lost turn (`unknown` `turn_lost`, H13): `lost`, or `answered` when its reply was
    produced; 202 when the state stays `unknown` after the frame; 409 `turn_not_lost` when Hermes
    still runs it. A body is ignored."""
    return await _gesture("resolve_lost", chat_msg_ref, request, response, actor)
