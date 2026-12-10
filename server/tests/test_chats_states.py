"""Gestures on an outgoing message (spec lot 2 §7.2; plan PR 2, N13; case 46). Pure."""

import pytest

from nexus.chats import states
from nexus.chats.models import STATES

UNKNOWN = {
    "reply_timeout": ("readback", "stop", "abandon"),
    "submit_lost": ("abandon",),  # no admission in hand: no read can find the turn (H6)
    "restart_in_flight": ("abandon",),
    "foreign_rows": ("readback", "abandon"),
    "gateway_refused": ("abandon",),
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


def test_abandon_retry_and_readback_are_served_until_the_rest_of_pr_4():
    # PR 4b: the routes `abandon` (PR 3), `retry` (4a) and `readback` exist; `stop` and
    # `resolve_lost` come with the next PR and are never offered before.
    assert states.AVAILABLE_ACTIONS == frozenset({"abandon", "retry", "readback"})
    assert states.READBACK_CODES == frozenset({"reply_timeout", "foreign_rows"})
    for state in STATES:
        for code in UNKNOWN:
            if state == "unknown":
                expected = (["readback", "abandon"] if code in states.READBACK_CODES
                            else ["abandon"])
            else:
                expected = ["retry"] if state == "failed" else []
            assert states.served(state, code) == expected


def test_retry_is_served_on_the_latest_outgoing_message_only():
    assert states.served("failed", "gateway_down", latest=True) == ["retry"]
    assert states.served("failed", "gateway_down", latest=False) == []
    assert states.served("unknown", "reply_timeout", latest=False) == ["readback", "abandon"]


def test_served_keeps_the_order_and_filters(monkeypatch):
    monkeypatch.setattr(states, "AVAILABLE_ACTIONS", frozenset({"abandon", "readback", "stop"}))
    assert states.served("unknown", "reply_timeout") == ["readback", "stop", "abandon"]
    assert states.served("failed", None) == []  # `retry` is not in the patched set
