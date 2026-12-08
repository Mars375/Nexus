"""Gestures on an outgoing message of the native chat (spec lot 2 §7.2; plan PR 2, N13). Pure.

`actions_for` is the table of §7.2; `served` filters it by `AVAILABLE_ACTIONS`, the gestures
whose route exists in this build: empty in PR 2 (PR 3 adds `abandon`, PR 4 the rest), so the
interface never offers a gesture it cannot perform. The transitions come with the worker (PR 3).
"""

from __future__ import annotations

# The order the interface shows them in (§7.2).
ACTIONS = ("retry", "readback", "stop", "resolve_lost", "abandon")
READBACK_CODES = frozenset({
    "reply_timeout", "submit_lost", "restart_in_flight", "foreign_rows", "gateway_refused",
})
AVAILABLE_ACTIONS: frozenset[str] = frozenset()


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


def served(state: str, code: str | None) -> list[str]:
    """The gestures of `actions_for` whose route exists in this build."""
    return [action for action in actions_for(state, code) if action in AVAILABLE_ACTIONS]
