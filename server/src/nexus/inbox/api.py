"""`GET /api/inbox` (VIEWS §4, ADR-028): what waits for the reader, one key per section.

Humans only (I2): the router dependency refuses an agent with 403 `human_only` before any
validation (422) or read. Every successful answer carries `Cache-Control: no-store` (an error
builds its own answer, with fixed words only). Nothing is masked here: everything returned was
masked at ingestion. No received value is echoed back.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from nexus import permissions
from nexus.auth.deps import Authenticated, authenticated_actor
from nexus.inbox.sections import snapshot
from nexus.tasks.api import SessionDep

LIMIT_MAX = 200


def human_inbox_actor(actor: Annotated[str, Depends(authenticated_actor)]) -> str:
    permissions.check_inbox(actor)
    return actor


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/inbox", tags=["inbox"], dependencies=[
    *Authenticated, Depends(human_inbox_actor), Depends(no_store)])


@router.get("")
def read_inbox(
    session: SessionDep, actor: Annotated[str, Depends(human_inbox_actor)],
    limit: Annotated[int, Query(ge=1, le=LIMIT_MAX)] = LIMIT_MAX,
) -> dict:
    """Each section with its provenance and state; `limit` cuts each list separately."""
    return snapshot(session, actor, limit)
