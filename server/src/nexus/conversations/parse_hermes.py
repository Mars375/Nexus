"""One Hermes `messages` row turned into a masked message (plan PR 6 §7, P7, P13): pure.

The row comes from `read_hermes` (text as bytes). It is judged in a fixed order: the session
id, the timestamp, the retention (an old row is never masked), the UTF-8 of the content, then
the author and the masking. A session id must fit the pattern the provenance rule of PR 7
will use, and its reference must survive `redact` untouched (P7).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

from nexus.conversations.masking import (
    TITLE_MAX,
    WORKSPACE_MAX,
    ParsedMessage,
    make_message,
    mask_field,
)
from nexus.conversations.state import SessionMeta
from nexus.secrets import redact

_SESSION_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
# 3000-01-01T00:00:00Z, exclusive: Windows refuses later instants, so every platform refuses them.
_TS_MAX = 32503680000
_ROLES = ("user", "assistant")
LINE_CODES = frozenset({"utf8", "field", "session_id", "old", "empty"})
BAD = frozenset({"utf8", "field", "session_id"})


@dataclass(frozen=True)
class HermesRow:
    kind: str  # message | skip | bad
    reason: str | None = None
    session_id: str | None = None
    message: ParsedMessage | None = None
    meta: SessionMeta | None = None


@lru_cache(maxsize=4096)
def valid_session_id(session_id: str) -> bool:
    """The id fits `[a-z0-9][a-z0-9_-]{0,127}` and `hermes-session:<id>/1` is not flagged."""
    if not _SESSION_ID.fullmatch(session_id):
        return False
    return not redact(f"hermes-session:{session_id}/1")[1]


def _ascii(value: object) -> str | None:
    if not isinstance(value, bytes):
        return None
    try:
        return value.decode("ascii")
    except UnicodeDecodeError:
        return None


def _utf8(value: object) -> str | None:
    if not isinstance(value, bytes):
        return None
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _instant(ts: object) -> datetime | None:
    if isinstance(ts, bool) or not isinstance(ts, int | float):
        return None
    if not math.isfinite(ts) or not 0 < ts < _TS_MAX:
        return None
    try:
        return datetime.fromtimestamp(ts, UTC)
    except (OSError, OverflowError, ValueError):  # Windows stops at year 3000
        return None


def _bad(reason: str, session_id: str | None = None) -> HermesRow:
    return HermesRow("bad", reason, session_id)


def _meta(session_id: str, row: tuple, metas: dict[str, SessionMeta] | None) -> SessionMeta:
    if metas is not None and session_id in metas:
        return metas[session_id]
    _, _, _, _, _, source, title, cwd, _ = row
    meta = SessionMeta(title=mask_field(_utf8(title), TITLE_MAX), title_kind="custom",
                       workspace=mask_field(_utf8(cwd), WORKSPACE_MAX), channel=_ascii(source))
    if metas is not None:
        metas[session_id] = meta
    return meta


def parse_row(row: tuple, *, helios_profile: str, not_before: datetime,
              metas: dict[str, SessionMeta] | None = None) -> HermesRow:
    """`row`: (id, session_id, role, timestamp, content, source, title, cwd, profile_name).
    `metas` caches the masked session fields for the pass (masked once per session)."""
    message_id, raw_session, raw_role, ts, content, _, _, _, profile = row
    session_id = _ascii(raw_session)
    if session_id is None or not valid_session_id(session_id):
        return _bad("session_id")
    at = _instant(ts)
    if at is None or not isinstance(message_id, int) or isinstance(message_id, bool):
        return _bad("field", session_id)
    if at < not_before:
        return HermesRow("skip", "old", session_id)
    text = _utf8(content)
    if text is None:
        return _bad("utf8", session_id)
    role = _ascii(raw_role)
    if role not in _ROLES:
        return _bad("field", session_id)
    if role == "user":
        author = "unknown"  # never verified (C4)
    else:
        author = "helios" if _utf8(profile) == helios_profile else "hermes"
    message = make_message(external_id=str(message_id), role=role, author=author, at=at,
                           text=text, model=None)
    if message is None:
        return HermesRow("skip", "empty", session_id)
    return HermesRow("message", None, session_id, message, _meta(session_id, row, metas))
