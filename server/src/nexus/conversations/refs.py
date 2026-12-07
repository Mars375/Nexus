"""Stable references of a conversation and of one of its messages (ADR-025 D12, PR 7 T1). Pure.

A message reference names the message at its source, not in the index: it survives a purge
and a new reading, while the `nx-msg-<n>` handle does not. One rule per source, matched whole
(`fullmatch`), built from the identifiers the ingestion guarantees:

- Claude: session = file name, message = `uuid` (lower-case UUIDs);
- Codex: session = `session_meta.payload.id` (UUID), message = the ordinal, 0 or more;
- Hermes: session id as `parse_hermes.valid_session_id`, message = `messages.id`, 1 or more.

A reference the masking would change is refused too: then `origin` (masked on write) and
`origin_message_ref` can never differ.

A message of the native chat (ADR-027, M11) has its own rule, outside `message_ref` (it has no
session): `nx-chatmsg-<n>`, the id of a `chat_messages` row. That table is the truth, with
AUTOINCREMENT, so the reference is stable and never handed out again, unlike the `nx-msg-<n>`
handle on the index (which `is_message_ref` keeps refusing). It is at most 23 characters long,
well under the 200 of `tasks.origin_message_ref`.
"""

from __future__ import annotations

import re

from nexus import secrets

_PREFIX = {"claude-code": "claude", "codex": "codex", "hermes": "hermes"}
_U = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_RULES = {
    "claude-code": re.compile(rf"claude-session:(?P<session>{_U})/(?P<message>{_U})"),
    "codex": re.compile(rf"codex-session:(?P<session>{_U})/(?P<message>0|[1-9][0-9]{{0,18}})"),
    "hermes": re.compile(
        r"hermes-session:(?P<session>[a-z0-9][a-z0-9_-]{0,127})/(?P<message>[1-9][0-9]{0,18})"
    ),
}

# 1 to 12 ASCII digits, no leading zero (stricter than the `nx-msg-` handle of `queries`).
_CHAT_MESSAGE = re.compile(r"nx-chatmsg-(?P<message>[1-9][0-9]{0,11})")
_CHAT_MESSAGE_MAX = 10**12 - 1


def session_ref(source: str, session_id: str) -> str:
    """`<prefix>-session:<id>`, as the conversation API has always given it (no check)."""
    return f"{_PREFIX[source]}-session:{session_id}"


def is_message_ref(raw: str) -> bool:
    """True when `raw` follows the whole rule of one source, or the native chat's rule."""
    return (any(rule.fullmatch(raw) for rule in _RULES.values())
            or parse_chat_message_ref(raw) is not None)


def message_ref(source: str, session_id: str, message_id: str) -> str | None:
    """The stable reference of a message, or None when its shape breaks its source's rule or
    when the masking would change it."""
    rule = _RULES.get(source)
    if rule is None:
        return None
    ref = f"{_PREFIX[source]}-session:{session_id}/{message_id}"
    if rule.fullmatch(ref) is None or secrets.redact(ref)[1]:
        return None
    return ref


def chat_message_ref(message_id: int) -> str | None:
    """`nx-chatmsg-<n>` for a native chat message, or None when `message_id` is not an integer
    from 1 to 12 digits (a bool is refused) or when the masking would change the reference."""
    if type(message_id) is not int or not 1 <= message_id <= _CHAT_MESSAGE_MAX:
        return None
    ref = f"nx-chatmsg-{message_id}"
    if secrets.redact(ref)[1]:
        return None
    return ref


def parse_chat_message_ref(raw: str) -> int | None:
    """The message id of a whole `nx-chatmsg-<n>` reference, or None for any other shape."""
    match = _CHAT_MESSAGE.fullmatch(raw) if isinstance(raw, str) else None
    return int(match["message"]) if match else None
