"""Gestures on an outgoing message (spec lot 2 §7.2; plan PR 2, N13; case 46). Pure."""

import pytest

from nexus.chats import states
from nexus.chats.models import STATES

UNKNOWN = {
    "reply_timeout": ("readback", "stop", "abandon"),
    "submit_lost": ("readback", "abandon"),
    "restart_in_flight": ("readback", "abandon"),
    "foreign_rows": ("readback", "abandon"),
    "gateway_refused": ("readback", "abandon"),
    "turn_lost": ("resolve_lost", "abandon"),
    "code_inconnu": ("abandon",),
    None: ("abandon",),
}


@pytest.mark.parametrize(("code", "expected"), list(UNKNOWN.items()))
def test_unknown_gestures_depend_on_the_code(code, expected):
    assert states.actions_for("unknown", code) == expected


def test_failed_is_retried_and_admitted_is_stopped():
    assert states.actions_for("failed", "restart_not_sent") == ("retry",)
    assert states.actions_for("failed", None) == ("retry",)
    assert states.actions_for("admitted", None) == ("stop",)


@pytest.mark.parametrize("state", [s for s in STATES if s not in ("failed", "admitted",
                                                                  "unknown")])
def test_other_states_have_no_gesture(state):
    assert states.actions_for(state, None) == ()
    assert states.actions_for(state, "reply_timeout") == ()


def test_only_abandon_is_served_until_pr_4():
    # Case 46 updated (C22): the route `abandon` exists since PR 3; the other gestures come
    # with PR 4 and are never offered before.
    assert states.AVAILABLE_ACTIONS == frozenset({"abandon"})
    for state in STATES:
        for code in UNKNOWN:
            assert states.served(state, code) == (["abandon"] if state == "unknown" else [])


def test_served_keeps_the_order_and_filters(monkeypatch):
    monkeypatch.setattr(states, "AVAILABLE_ACTIONS", frozenset({"abandon", "readback"}))
    assert states.served("unknown", "reply_timeout") == ["readback", "abandon"]
    assert states.served("failed", None) == []
