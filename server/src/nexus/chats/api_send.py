"""Write routes of the native chat (ADR-027; plan lot 2 PR 2, N3 to N12, N15, N18, N19; PR 3,
G19).

Same dependencies as the read router (humans only, `no-store`). Nothing here calls Hermes: a
message is written `queued` and waits for the worker of PR 3 (none yet: it becomes `failed`
`restart_not_sent` at the next start, N20); Abandon only changes Nexus's own record. The order
of the checks of a send is canonical (N3): form, thread, raw text, key, masked text, replay,
channel, profile, turn, capacity, rate, then the confirmation of the masking, so Loïc never
confirms a text refused afterwards.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from nexus.auth.deps import Authenticated
from nexus.chats import api, compose, http, store, turns
from nexus.chats import settings as chat_settings
from nexus.chats.models import ChatMessage, ChatThread
from nexus.chats.schemas import ChatDeleteIn, ChatIn, ChatMessageIn, ChatMessageOut, ChatThreadOut
from nexus.clock import now
from nexus.config import Settings
from nexus.conversations import retention, to_task
from nexus.tasks import api as tasks_api

log = logging.getLogger("nexus.chats")

SessionDep = http.SessionDep
ActorDep = http.ActorDep
# The agents each channel reaches (spec §3.2).
SERVED = {"hermes-gateway": frozenset({"helios"})}

router = APIRouter(prefix="/api", tags=["chats"], dependencies=[
    *Authenticated, Depends(http.human_chat_actor), Depends(http.no_store)])


def channel_disabled() -> HTTPException:
    return http.refused(409, "channel_disabled",
                        "canal du chat éteint : ni nouvelle discussion ni envoi")


def served(settings: Settings, thread: ChatThread) -> bool:
    """Read at every request (N12): switching the channel off refuses the next send."""
    return (chat_settings.gateway_enabled(settings)
            and thread.agent in SERVED.get(thread.channel, frozenset()))


def check_profile(settings: Settings, thread: ChatThread) -> None:
    """A thread begun under another Hermes profile is never continued (N11)."""
    if (thread.hermes_session_id is not None
            and thread.hermes_profile != settings.hermes_profile):
        raise http.refused(409, "profile_changed",
                           "profil Hermes changé depuis le début de cette discussion : "
                           "ouvre une nouvelle discussion")


def http_refusal(refusal: store.Refusal) -> HTTPException:
    return http.refused(refusal.status, refusal.code, refusal.message, refusal.headers)


@router.post("/chats", status_code=201)
def create_chat(body: ChatIn, request: Request, session: SessionDep,
                actor: ActorDep) -> ChatThreadOut:
    """A new thread, without calling Hermes: its session is born with the first send."""
    if not chat_settings.gateway_enabled(request.app.state.settings):
        raise channel_disabled()
    with http.db_errors("create"):
        thread = store.create_thread(session, actor, body.title)
    return api.thread_out(thread, now())


def _composed(body: ChatMessageIn) -> compose.Composed:
    """Steps 4 to 6 of N3: the raw text, the key, then the masked text."""
    try:
        compose.check_raw(body.text)
        compose.check_client_key(body.client_key)
        return compose.mask(body.text)
    except compose.TextRefused as refused:
        raise http.refused(422, refused.code, refused.message) from None


def _confirm_required(composed: compose.Composed) -> HTTPException:
    """The only answer that carries a text: the masked one, to the human who just wrote it."""
    return HTTPException(409, {
        "code": "redaction_confirm_required",
        "message": "texte masqué : Helios recevra exactement ce texte ; confirme-le",
        "redacted_text": composed.masked, "redacted_sha256": composed.sha256,
    }, headers=http.NO_STORE)


@router.post("/chats/messages/{chat_msg_ref}/tasks", status_code=201)
def create_task_from_chat_message(chat_msg_ref: str, body: to_task.MessageTaskIn,
                                  session: SessionDep, actor: ActorDep) -> tasks_api.TaskOut:
    """A task born from a native message (N19): nothing of the message is copied (C12)."""
    message_id = http.parse_chat_message_ref(chat_msg_ref)
    if message_id is None:
        raise http.message_not_found()
    with http.db_errors("to_task"):
        try:
            task = to_task.create_from_chat_message(session, message_id, body, actor)
            tasks_api.commit(session)
        except to_task.MessageGone:
            raise http.message_not_found() from None
        return tasks_api.to_out(session, task)


@contextmanager
def _gesture_guard(worker, message_id: int) -> Iterator[None]:
    """The guard of the gestures of a message, taken at once or refused; no worker (channel
    off), no gesture can run: no guard."""
    if worker is None:
        yield
        return
    with worker.hold(message_id, remote=False) as taken:
        if not taken:
            raise http.refused(409, "gesture_pending",
                               "message : un geste est déjà en cours ; réessaie dans un instant")
        yield


@router.post("/chats/messages/{chat_msg_ref}/abandon")
def abandon_message(chat_msg_ref: str, request: Request, session: SessionDep,
                    actor: ActorDep) -> ChatMessageOut:
    """Stop waiting for an outgoing message in an unknown state (G19): Nexus's record only, its
    thread is free again; Hermes is never called, the channel on or off. A body is ignored.
    Again on an abandoned message: the same answer (idempotent). With a chat worker, under the
    guard of the gestures of the message (H14): a gesture in flight gives 409 `gesture_pending`,
    nothing written, and a gesture that comes meanwhile gets the same."""
    message_id = http.parse_chat_message_ref(chat_msg_ref)
    if message_id is None:
        raise http.message_not_found()
    with http.db_errors("abandon"):
        with _gesture_guard(request.app.state.chat_worker, message_id):
            moved = turns.abandon(session, message_id)
        # Read after the write, never before: what won if the guarded UPDATE matched nothing.
        found = session.get(ChatMessage, message_id, populate_existing=True)
        if found is None:
            raise http.message_not_found()
        if not moved and (found.direction, found.state) != ("out", "abandoned"):
            raise http.refused(409, "wrong_state",
                               "message : ce geste n'est pas permis dans son état actuel")
    if moved:
        log.info("chat : message nx-chatmsg-%d abandonné par %s", message_id, actor)
    return api.message_out(found, now())


@router.post("/chats/{chat_ref}/messages", status_code=202)
def send_message(chat_ref: str, body: ChatMessageIn, request: Request, response: Response,
                 session: SessionDep, actor: ActorDep) -> ChatMessageOut:
    """Write the message `queued` (202); the same key and body again is a 200 read-back."""
    settings = request.app.state.settings
    retries = request.app.state.chat_retries
    with http.db_errors("send"):
        thread = api.load_thread(session, chat_ref)
        composed = _composed(body)
        try:
            found = store.replay(session, thread.id, body.client_key, composed.masked)
            if found is not None:
                response.status_code = 200
                return api.message_out(found, now())
            if not served(settings, thread):
                raise channel_disabled()
            check_profile(settings, thread)
            try:
                store.check_turn(session, thread.id, retries)
            except store.Refusal:
                # The same send may have committed between the replay read and these reads:
                # an identical replay gets the original back, even under concurrency.
                found = store.replay(session, thread.id, body.client_key, composed.masked)
                if found is None:
                    raise
                response.status_code = 200
                return api.message_out(found, now())
            if compose.confirmation_needed(composed, body.confirm_redacted_sha256):
                raise _confirm_required(composed)
            with retries.hold():  # a retry counts in the rate: one transaction at a time
                message, created = store.enqueue(session, thread.id, actor, composed,
                                                 body.client_key, retries)
        except store.Refusal as refusal:
            raise http_refusal(refusal) from None
        except store.ThreadGone:
            raise http.thread_not_found() from None
    if not created:
        response.status_code = 200
    return api.message_out(message, now())


@router.delete("/chats/{chat_ref}", status_code=204)
def delete_chat(chat_ref: str, body: ChatDeleteIn, request: Request, session: SessionDep,
                actor: ActorDep) -> None:
    """Delete a thread and its messages for good (they survive in the existing backups until
    their rotation). The WAL is checkpointed so the text leaves the disk; a busy checkpoint is
    handed to the loop of the conversations (N18)."""
    thread_id = http.parse_chat_ref(chat_ref)
    if thread_id is None:
        raise http.thread_not_found()
    with http.db_errors("delete"):
        try:
            count = store.delete_thread(session, thread_id)
        except store.ThreadGone:
            raise http.thread_not_found() from None
        except store.Refusal as refusal:
            raise http_refusal(refusal) from None
    log.info("chat : discussion nx-chat-%d supprimée par %s (%d messages)", thread_id, actor,
             count)
    if not retention.checkpoint(request.app.state.settings.db_path):
        request.app.state.conversations.request_checkpoint()
