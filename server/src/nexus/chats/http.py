"""What the two routers of the native chat share (ADR-027, plan lot 2 PR 2, N1, N2, N21, N24).

Every route needs a token (ADR-020) **and** a human actor: the router dependency refuses an
agent with 403 `human_only` before any validation or read (N2). Every successful answer carries
`Cache-Control: no-store` (an error builds its own answer, with fixed words only; the 409
`redaction_confirm_required` sets the header itself). No received value (reference, cursor,
query, text, key) is ever echoed back, in an answer or a log (N23).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus import permissions
from nexus.auth.deps import authenticated_actor, get_session
from nexus.conversations import passes, refs

log = logging.getLogger("nexus.chats")

NO_STORE = {"Cache-Control": "no-store"}
SOURCE = "nexus.db"
THREAD_NOT_FOUND = {"code": "not_found", "message": "discussion introuvable"}
MESSAGE_NOT_FOUND = {"code": "not_found", "message": "message introuvable"}
# 1 to 12 ASCII digits, no leading zero, matched whole (N24).
_CHAT_REF = re.compile(r"nx-chat-(?P<id>[1-9][0-9]{0,11})", re.ASCII)

SessionDep = Annotated[Session, Depends(get_session)]


def human_chat_actor(actor: Annotated[str, Depends(authenticated_actor)]) -> str:
    permissions.check_chats(actor)
    return actor


ActorDep = Annotated[str, Depends(human_chat_actor)]


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def parse_chat_ref(raw: str) -> int | None:
    """The thread id of a whole `nx-chat-<n>`, else None."""
    match = _CHAT_REF.fullmatch(raw) if isinstance(raw, str) else None
    return int(match["id"]) if match else None


def parse_chat_message_ref(raw: str) -> int | None:
    return refs.parse_chat_message_ref(raw)


def refused(status: int, code: str, message: str, headers: dict[str, str] | None = None
            ) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message}, headers=headers)


def thread_not_found() -> HTTPException:
    return HTTPException(404, THREAD_NOT_FOUND)


def message_not_found() -> HTTPException:
    return HTTPException(404, MESSAGE_NOT_FOUND)


@contextmanager
def db_errors(route: str) -> Iterator[None]:
    """A database error becomes a fixed answer and one fixed log line, without SQL nor
    parameter (N21): an uncaught one would be traced with its bound text."""
    try:
        yield
    except SQLAlchemyError as exc:
        code = passes.db_code(exc)
        orig = getattr(exc, "orig", None)
        name = getattr(orig, "sqlite_errorname", None) or type(orig or exc).__name__
        log.warning("chats api : %s (%s, %s)", route, code, name)
        if code == "db_busy":
            raise HTTPException(503, {
                "code": "index_busy",
                "message": "discussions : base occupée, réessaie dans un instant",
            }, headers={"Retry-After": "1"}) from None
        raise HTTPException(500, {
            "code": "index_error", "message": "discussions : base illisible",
        }) from None
