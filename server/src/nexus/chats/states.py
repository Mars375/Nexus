"""Gestures on an outgoing message of the native chat (spec lot 2 §7.2; plan PR 2, N13). Pure.

`actions_for` is the table of §7.2; `served` filters it by `AVAILABLE_ACTIONS`, the gestures
whose route exists in this build: `abandon` since PR 3 (G19), `retry` since PR 4a, `readback`
since PR 4b, the rest with the next PR of PR 4, so the interface never offers a gesture it
cannot perform. The transitions are in `transitions`.
"""

from __future__ import annotations

# The order the interface shows them in (§7.2).
ACTIONS = ("retry", "readback", "stop", "resolve_lost", "abandon")
# Only the codes that hold an admission can be read back (H6): without one no read finds the turn.
READBACK_CODES = frozenset({"reply_timeout", "foreign_rows"})
AVAILABLE_ACTIONS: frozenset[str] = frozenset({"abandon", "retry", "readback"})


def actions_for(state: str, code: str | None) -> tuple[str, ...]:
    """Every gesture §7.2 admits on an outgoing message in `state` with `code`."""
    if state == "failed":
        return ("retry",)
    if state == "admitted":
        return ("stop",)
    if state != "unknown":
        return ()
    found = set()
    if code in READBACK_CODES:
        found.add("readback")
    if code == "reply_timeout":
        found.add("stop")
    if code == "turn_lost":
        found.add("resolve_lost")
    found.add("abandon")
    return tuple(action for action in ACTIONS if action in found)


def served(state: str, code: str | None, *, latest: bool = True) -> list[str]:
    """The gestures of `actions_for` whose route exists in this build; `retry` only on the latest
    outgoing message of its thread (`latest`, H2, H10)."""
    return [action for action in actions_for(state, code)
            if action in AVAILABLE_ACTIONS and (latest or action != "retry")]
