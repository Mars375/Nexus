"""`GET /api/planning` (VIEWS §5, ADR-028 I7): what comes, one key per section.

Humans only (I2): the router dependency refuses an agent with 403 `human_only` before any
validation (422) or read. Every successful answer carries `Cache-Control: no-store`. `from` is a
Paris day (`AAAA-MM-JJ`, today by default), `days` the length of the window (1 to 62, 14 by
default). No received value is echoed back: an invalid one is a 422 with fixed words.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BeforeValidator

from nexus import permissions
from nexus.auth.deps import Authenticated, authenticated_actor
from nexus.planning.sections import snapshot
from nexus.planning.window import DAYS_DEFAULT, DAYS_MAX, parse_day
from nexus.tasks.api import SessionDep


def human_planning_actor(actor: Annotated[str, Depends(authenticated_actor)]) -> str:
    permissions.check_planning(actor)
    return actor


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/planning", tags=["planning"], dependencies=[
    *Authenticated, Depends(human_planning_actor), Depends(no_store)])

Day = Annotated[date | None, BeforeValidator(parse_day), Query(alias="from")]


@router.get("")
def read_planning(
    request: Request, session: SessionDep,
    actor: Annotated[str, Depends(human_planning_actor)],
    first: Day = None,
    days: Annotated[int, Query(ge=1, le=DAYS_MAX)] = DAYS_DEFAULT,
) -> dict:
    """Each section with its provenance, its state and the window it read."""
    return snapshot(session, actor, first, days, getattr(request.app.state, "cron", None))
