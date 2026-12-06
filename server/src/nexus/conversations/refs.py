"""Stable references of a conversation and of one of its messages (ADR-025 D12, PR 7 T1). Pure.

A message reference names the message at its source, not in the index: it survives a purge
and a new reading, while the `nx-msg-<n>` handle does not. One rule per source, matched whole
(`fullmatch`), built from the identifiers the ingestion guarantees:

- Claude: session = file name, message = `uuid` (lower-case UUIDs);
- Codex: session = `session_meta.payload.id` (UUID), message = the ordinal, 0 or more;
- Hermes: session id as `parse_hermes.valid_session_id`, message = `messages.id`, 1 or more.

A reference the masking would change is refused too: then `origin` (masked on write) and
`origin_message_ref` can never differ.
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


def session_ref(source: str, session_id: str) -> str:
    """`<prefix>-session:<id>`, as the conversation API has always given it (no check)."""
    return f"{_PREFIX[source]}-session:{session_id}"


def is_message_ref(raw: str) -> bool:
    """True when `raw` follows the whole rule of one source."""
    return any(rule.fullmatch(raw) for rule in _RULES.values())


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
