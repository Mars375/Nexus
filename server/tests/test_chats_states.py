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


def test_abandon_and_retry_are_served_until_the_rest_of_pr_4():
    # PR 4a (R8): the routes `abandon` (PR 3) and `retry` exist; the other gestures come with
    # the next PRs of PR 4 and are never offered before.
    assert states.AVAILABLE_ACTIONS == frozenset({"abandon", "retry"})
    for state in STATES:
        for code in UNKNOWN:
            expected = ["abandon"] if state == "unknown" else (
                ["retry"] if state == "failed" else [])
            assert states.served(state, code) == expected


def test_retry_is_served_on_the_latest_outgoing_message_only():
    assert states.served("failed", "gateway_down", latest=True) == ["retry"]
    assert states.served("failed", "gateway_down", latest=False) == []
    assert states.served("unknown", "reply_timeout", latest=False) == ["abandon"]


def test_served_keeps_the_order_and_filters(monkeypatch):
    monkeypatch.setattr(states, "AVAILABLE_ACTIONS", frozenset({"abandon", "readback"}))
    assert states.served("unknown", "reply_timeout") == ["readback", "abandon"]
    assert states.served("failed", None) == []  # `retry` is not in the patched set
