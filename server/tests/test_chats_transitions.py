"""The transition table of an outgoing chat message and the issue of a terminal receipt (plan lot 2
PR 3, G10, G11, G13; cases C1, C2). Pure: the expected table is written out here, never derived
from the module, so a change of the table has to change this file too."""

import itertools

import pytest

from nexus.chats import transitions
from nexus.chats.models import STATES

BEFORE_FRAME = {
    "hermes_bin_missing", "gateway_down", "gateway_timeout", "gateway_incompatible",
    "gateway_profile", "gateway_draining", "gateway_inaccessible", "gateway_not_local",
    "gateway_outdated", "gateway_protocol", "gateway_session_id", "gateway_transcript",
}
AFTER_FRAME = {"submit_lost", "gateway_refused", "restart_in_flight", "reply_timeout",
               "turn_lost", "foreign_rows"}
TURN_ENDS = {"turn_failed", "turn_interrupted", "turn_outcome_unknown"}
OTHERS = {"chat_capacity", "restart_not_sent", "profile_changed"}
CODES = BEFORE_FRAME | AFTER_FRAME | TURN_ENDS | OTHERS
ANY = None  # any current code

# (from, to) -> (new codes admitted, current codes admitted or ANY), the table of §4.
EXPECTED = {
    ("queued", "submitting"): ({None}, ANY),
    ("queued", "failed"): (BEFORE_FRAME | {"chat_capacity", "profile_changed",
                                           "restart_not_sent"}, ANY),
    ("submitting", "admitted"): ({None}, ANY),
    ("submitting", "failed"): (BEFORE_FRAME | {"gateway_refused"}, ANY),
    ("submitting", "unknown"): ({"submit_lost", "gateway_refused", "restart_in_flight"}, ANY),
    ("admitted", "answered"): ({None}, ANY),
    ("admitted", "failed_after_submit"): ({"turn_failed", "turn_outcome_unknown"}, ANY),
    ("admitted", "cancelled"): ({"turn_interrupted"}, ANY),
    ("admitted", "unknown"): ({"reply_timeout", "turn_lost", "foreign_rows"}, ANY),
    ("failed", "queued"): ({None}, ANY),
    # PR 4a (H4): an admission in hand is what the codes below say (plan §3).
    ("unknown", "admitted"): ({None}, {"reply_timeout", "foreign_rows"}),
    ("unknown", "answered"): ({None}, {"reply_timeout", "foreign_rows", "turn_lost"}),
    ("unknown", "failed_after_submit"): ({"turn_failed", "turn_outcome_unknown"},
                                         {"reply_timeout", "foreign_rows"}),
    ("unknown", "cancelled"): ({"turn_interrupted"}, {"reply_timeout", "foreign_rows"}),
    ("unknown", "unknown"): ({"turn_lost", "foreign_rows"}, {"reply_timeout", "foreign_rows"}),
    ("unknown", "lost"): ({None}, {"turn_lost"}),
    ("unknown", "abandoned"): ({None}, ANY),
}


def admitted(source, target, code, current) -> bool:
    try:
        transitions.check(source, target, code, current=current)
    except ValueError:
        return False
    return True


def expected(source, target, code, current) -> bool:
    row = EXPECTED.get((source, target))
    if row is None:
        return False
    codes, currents = row
    return code in codes and (currents is ANY or current in currents)


def test_the_codes_are_closed_and_fit_the_column():
    assert transitions.BEFORE_FRAME == BEFORE_FRAME
    assert transitions.AFTER_FRAME == AFTER_FRAME
    assert transitions.TURN_ENDS == TURN_ENDS
    assert transitions.CODES == CODES
    assert transitions.PERMANENT == {
        "hermes_bin_missing", "gateway_incompatible", "gateway_profile", "gateway_not_local",
        "gateway_outdated", "gateway_protocol", "gateway_session_id", "profile_changed"}
    assert all(len(code) <= 32 for code in CODES)  # state_code is String(32)
    assert transitions.PRE_ADMISSION_REFUSALS == frozenset()  # G18: nothing measured yet


def test_transition_table():
    codes = sorted(CODES) + [None]
    for source, target in itertools.product(STATES, STATES):
        for code, current in itertools.product(codes, codes):
            assert admitted(source, target, code, current) == expected(
                source, target, code, current), (source, target, code, current)


@pytest.mark.parametrize(("source", "target", "code", "current"), [
    ("submitting", "failed", "submit_lost", None),
    ("submitting", "failed", "restart_in_flight", None),
    ("submitting", "failed", "chat_capacity", None),
    ("unknown", "cancelled", "turn_interrupted", "turn_lost"),
    ("unknown", "admitted", None, "submit_lost"),
    ("unknown", "answered", None, "restart_in_flight"),
    ("unknown", "failed_after_submit", "turn_failed", "gateway_refused"),
    ("unknown", "unknown", "turn_lost", "turn_lost"),
    ("unknown", "unknown", "reply_timeout", "reply_timeout"),
    ("unknown", "failed_after_submit", "turn_failed", "turn_lost"),
    ("unknown", "cancelled", "turn_interrupted", None),
    ("unknown", "lost", None, "reply_timeout"),
    ("unknown", "lost", None, None),
    ("answered", "unknown", "foreign_rows", None),
    ("abandoned", "unknown", "turn_lost", None),
    ("received", "abandoned", None, None),
])
def test_refused_transitions_name_states_and_codes_only(source, target, code, current):
    with pytest.raises(ValueError) as refused:
        transitions.check(source, target, code, current=current)
    assert source in str(refused.value) and target in str(refused.value)


def test_unknown_names_are_refused_without_echo():
    marker = "zq" + "7" * 10
    for args in [(marker, "failed", None), ("queued", marker, None), ("queued", "failed", marker)]:
        with pytest.raises(ValueError) as refused:
            transitions.check(*args)
        assert marker not in str(refused.value)


@pytest.mark.parametrize(("outcome", "issue"), [
    ("completed", ("answered", None)),
    ("failed", ("failed_after_submit", "turn_failed")),
    ("cancelled", ("cancelled", "turn_interrupted")),
    ("interrupted", ("cancelled", "turn_interrupted")),
    ("Completed", ("failed_after_submit", "turn_outcome_unknown")),
    ("completed ", ("failed_after_submit", "turn_outcome_unknown")),
    ("timeout", ("failed_after_submit", "turn_outcome_unknown")),
    ("", ("failed_after_submit", "turn_outcome_unknown")),
    (None, ("failed_after_submit", "turn_outcome_unknown")),
])
def test_outcome_mapping(outcome, issue):
    assert transitions.outcome(outcome) == issue
    state, code = issue
    transitions.check("admitted", state, code)  # every issue is a transition of the table


def test_answered_only_from_completed():
    seen = {transitions.outcome(value) for value in
            ["failed", "cancelled", "interrupted", "unknown", "", None, "COMPLETED", "done"]}
    assert all(state != "answered" for state, _ in seen)
