"""Strict attribution of the rows of a turn (plan lot 2 PR 3, G11, G15, G16; spec §4.6). Pure.

The rows are those of `session.transcript` read from the start cursor of the turn to an empty
page. The canonical `prompt.submit` returns no `user_row_id` and the rows carry no admission id
(constats 8 and 11): our user row is the **only** user row after the cursor, with **exactly**
the masked body sent. Anything else (a row written by another surface, a text normalised by
Hermes, a rewritten transcript, a malformed row) is ambiguous, and an ambiguous turn stores
nothing (`unknown` `foreign_rows`). Rejected: attributing by order alone, or reading again from
the start after a `reset`.

Nothing received reaches a `repr`, an error or a log: the replies are masked here (G16) and
their bodies are left out of every `repr`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from nexus.chats import transitions
from nexus.chats.gateway_shapes import Page, Receipt
from nexus.chats.models import BODY_MAX
from nexus.conversations import masking

REPLIES_MAX = 500
_BEFORE_OURS = frozenset({"assistant", "tool"})  # the rows of another turn still running


class _Ambiguous:
    def __repr__(self) -> str:
        return "AMBIGUOUS"


AMBIGUOUS = _Ambiguous()


@dataclass(frozen=True)
class Reply:
    """One reply of Helios, masked then cut to the body bound of the chat."""

    row_id: int
    body: str = field(repr=False)
    redacted: bool
    truncated: bool


@dataclass(frozen=True)
class Attributed:
    user_row_id: int
    replies: tuple[Reply, ...]


@dataclass(frozen=True)
class Conclusion:
    """What the final write of a turn records: the state and code of the outgoing message, the
    row of its user line, and the replies to store (none when nothing is attributed)."""

    state: str
    code: str | None
    user_row_id: int | None
    replies: tuple[Reply, ...]


def _row_id(value: object) -> int | None:
    # `bool` is an `int`: `True` is not a row id.
    return value if type(value) is int else None


def _reply_text(row: dict) -> str | None:
    """The text of an assistant row that answers, or None (another display kind, no text)."""
    if row.get("display_kind") is not None:
        return None
    text = row.get("text")
    return text if isinstance(text, str) and text.strip() else None


def _scan(rows: Iterable[object], sent: str):
    """The user row id and the raw replies `(row_id, text, truncated)`, or `AMBIGUOUS`."""
    seen: set[int] = set()
    user: int | None = None
    replies: list[tuple[int, str, bool]] = []
    for row in rows:
        if not isinstance(row, dict):
            return AMBIGUOUS
        if row.get("row_kind") == "compaction":
            continue
        role, row_id = row.get("role"), _row_id(row.get("row_id"))
        if row.get("row_kind") != "message" or not isinstance(role, str) or row_id is None:
            return AMBIGUOUS
        if row_id in seen:
            return AMBIGUOUS
        seen.add(row_id)
        if role == "user":
            text = row.get("text")
            if user is not None or not isinstance(text, str) or text != sent:
                return AMBIGUOUS
            user = row_id
        elif user is None:
            if role in _BEFORE_OURS:
                return AMBIGUOUS
        elif role == "assistant" and (text := _reply_text(row)) is not None:
            replies.append((row_id, text, row.get("truncated") is True))
            if len(replies) > REPLIES_MAX:
                return AMBIGUOUS
    if user is None:
        return AMBIGUOUS
    return user, replies


def attribute(pages: Iterable[Page], sent: str) -> Attributed | _Ambiguous:
    """The turn of the outgoing message whose masked body is `sent`, from the pages read since
    its start cursor; `AMBIGUOUS` unless every rule of G15 holds."""
    rows: list[object] = []
    for page in pages:
        if page.reset is not False:
            return AMBIGUOUS
        rows.extend(page.rows)
    scanned = _scan(rows, sent)
    if scanned is AMBIGUOUS:
        return AMBIGUOUS
    user, raw = scanned
    replies = []
    for row_id, text, cut_by_hermes in raw:
        masked = masking.mask_text(text, BODY_MAX)
        if masked is None:  # nothing left once masked: skipped
            continue
        body, redacted, truncated = masked
        replies.append(Reply(row_id, body, redacted, truncated or cut_by_hermes))
    return Attributed(user, tuple(replies))


def conclude(receipt: Receipt, attribution: Attributed | _Ambiguous) -> Conclusion:
    """The issue of a turn whose receipt is terminal (G11): every end stores the attributed
    replies (a partial answer of an interrupted turn included), but a completed turn without
    any reply is never "answered", and an ambiguous turn stores nothing."""
    if receipt.status != "terminal":
        raise ValueError("conclusion d'un tour sans reçu terminal")
    if not isinstance(attribution, Attributed):
        return Conclusion("unknown", "foreign_rows", None, ())
    state, code = transitions.outcome(receipt.outcome)
    if state == "answered" and not attribution.replies:
        return Conclusion("unknown", "foreign_rows", None, ())
    return Conclusion(state, code, attribution.user_row_id, attribution.replies)
