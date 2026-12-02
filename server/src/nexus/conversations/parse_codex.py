"""Extraction of one Codex rollout line (spec §3.2, §6.5; ADR-025 D3, D5; plan PR 3 §3.1).

Pure: bytes in, a `CodexLine` out. Only two line types are read: `session_meta` at the very
start of the file (its `id` and `cwd`, nothing else) and `response_item` whose payload is a
`message` of role `user` or `assistant` (its `input_text` or `output_text` blocks). Every other
type (`turn_context`, `event_msg`, `compacted`, `world_state`, reasoning, tool calls...) is
ignored without reading any other field of it. Every test that rejects a line runs before any
masking: a `developer` message, an ignored type or a message of injected blocks only never
costs a `redact`.
User blocks Codex injects itself (environment, AGENTS.md, plugins) are dropped one by one
before the join; a secret that may span the boundary of a dropped block masks the message.
Reasons are fixed codes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from nexus.conversations import lines, masking
from nexus.conversations.masking import ParsedMessage

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TEXT_BLOCKS = {"user": "input_text", "assistant": "output_text"}
# `user` comes with no proof that Loïc typed it (C4): `unknown`, as Claude without `origin`.
AUTHORS = {"user": "unknown", "assistant": "codex"}
# Closed list, from the survey of the real rollouts (counts only, PR 3): blocks Codex
# writes itself into a `user` message, judged on the raw block after `lstrip()`.
INJECTED = ("<environment_context>", "# AGENTS.md instructions for ", "<recommended_plugins>")
ORDINAL_MAX = (1 << 63) - 1


@dataclass(frozen=True)
class CodexLine:
    kind: Literal["message", "session", "ignored", "skipped", "bad"]
    reason: str | None = None
    message: ParsedMessage | None = None
    session_id: str | None = None
    workspace: str | None = None
    joins: int = 0  # text blocks joined by `masking.join_blocks` (kept blocks - 1)


IGNORED = CodexLine("ignored")


def _bad(reason: str) -> CodexLine:
    return CodexLine("bad", reason)


def _skipped(reason: str) -> CodexLine:
    return CodexLine("skipped", reason)


def _session(payload: object) -> CodexLine:
    if not isinstance(payload, dict):
        return _bad("field")
    session_id = payload.get("id")
    if not (isinstance(session_id, str) and _UUID.fullmatch(session_id)):
        return _bad("field")
    return CodexLine("session", session_id=session_id,
                     workspace=masking.mask_field(payload.get("cwd"), masking.WORKSPACE_MAX))


def _texts(role: str, content: list) -> tuple[list[str], list[bool]]:
    """The text blocks of `role`, in order, and which of them Codex injected (`user` only)."""
    kind = TEXT_BLOCKS[role]
    parts = [block["text"] for block in content
             if isinstance(block, dict) and block.get("type") == kind
             and isinstance(block.get("text"), str)]
    if role != "user":
        return parts, [False] * len(parts)
    return parts, [part.lstrip().startswith(INJECTED) for part in parts]


def _text(parts: list[str], injected: list[bool]) -> tuple[str, int]:
    """The kept blocks joined, and the joins judged. When a block was dropped, every join of
    the raw blocks is judged first by `join_blocks` itself (glued context on both sides, its
    join cap): a secret split across an injected block and one or more kept blocks would
    leave its kept part unmasked once the injected block is gone, so the whole message is
    masked then (over-masking, as `join_blocks` does). The kept blocks are then joined, which
    judges the joins their removal creates."""
    kept = [part for part, dropped in zip(parts, injected, strict=True) if not dropped]
    if len(kept) == len(parts):
        return masking.join_blocks(kept), len(kept) - 1
    joins = len(parts) - 1 + len(kept) - 1
    if masking.join_blocks(parts).masked:
        return masking.masked_whole(), joins
    return masking.join_blocks(kept), joins


def parse_line(data: bytes, *, at_file_start: bool, not_before: datetime) -> CodexLine:
    """One line (without its `\\n`). Only the first line of the file can be a `session_meta`;
    a later one (Codex writes a second one in some rollouts) is ignored, never masked."""
    line = lines.decode(data, at_file_start)
    if line is None:
        return IGNORED
    if isinstance(line, str):
        return _bad(line)
    kind = line.get("type")
    if not isinstance(kind, str):  # a list or an object is not hashable
        return IGNORED
    if kind == "session_meta":
        return _session(line.get("payload")) if at_file_start else IGNORED
    if kind != "response_item":
        return IGNORED
    payload = line.get("payload")
    if not isinstance(payload, dict):
        return _bad("field")
    if payload.get("type") != "message":
        return IGNORED
    role = payload.get("role")
    if not isinstance(role, str) or role not in TEXT_BLOCKS:
        return _skipped("role")
    ordinal, at = line.get("ordinal"), lines.instant(line.get("timestamp"))
    if type(ordinal) is not int or not 0 <= ordinal <= ORDINAL_MAX or at is None:
        return _bad("field")
    content = payload.get("content")
    if not isinstance(content, list):
        return _bad("field")
    parts, injected = _texts(role, content)
    if all(injected):  # no block at all, or only injected ones
        return _skipped("injected" if parts else "empty")
    if at.astimezone(UTC) < not_before.astimezone(UTC):
        return _skipped("old")
    text, joins = _text(parts, injected)
    try:
        parsed = masking.make_message(external_id=str(ordinal), role=role,
                                      author=AUTHORS[role], at=at, text=text)
    except ValueError:
        return _bad("field")
    if parsed is None:
        return _skipped("empty")
    return CodexLine("message", message=parsed, joins=joins)
