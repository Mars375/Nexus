"""The transitions of an outgoing chat message (plan lot 2 PR 3, G10, G11, G13; spec §4.5). Pure.

`check` is called by every write of `turns` before it writes: a transition off the table is a
programming error, refused with the names of the states and codes only. The table holds every
transition of the spec, those of PR 4 included (retry, readback, stop, resolve lost); PR 4a
aligned the codes `unknown` may leave from (H4). `states` keeps the gestures offered.
"""

from __future__ import annotations

from nexus.chats.models import STATES

# G10: the closed codes, before the `prompt.submit` frame, after it, and the ends of a turn.
BEFORE_FRAME = frozenset({
    "hermes_bin_missing", "gateway_down", "gateway_timeout", "gateway_incompatible",
    "gateway_profile", "gateway_draining", "gateway_inaccessible", "gateway_not_local",
    "gateway_outdated", "gateway_protocol", "gateway_session_id", "gateway_transcript",
})
PERMANENT = frozenset({
    "hermes_bin_missing", "gateway_incompatible", "gateway_profile", "gateway_not_local",
    "gateway_outdated", "gateway_protocol", "gateway_session_id", "profile_changed",
})
AFTER_FRAME = frozenset({
    "submit_lost", "gateway_refused", "restart_in_flight", "reply_timeout", "turn_lost",
    "foreign_rows",
})
TURN_ENDS = frozenset({"turn_failed", "turn_interrupted", "turn_outcome_unknown"})
CODES = BEFORE_FRAME | AFTER_FRAME | TURN_ENDS | {
    "chat_capacity", "restart_not_sent", "profile_changed"}
# G18: the refusals of `prompt.submit` proven to come before any admission. None is measured:
# every refusal is uncertain (`unknown` `gateway_refused`) until a PR of its own measures one.
PRE_ADMISSION_REFUSALS: frozenset[str] = frozenset()

_NONE = frozenset({None})
_ANY = None  # the transition does not depend on the current code
_ENDS = frozenset({"turn_failed", "turn_outcome_unknown"})
# H4: the codes born of `admitted → unknown`, the only ones with an admission id in hand; the
# codes born of `submitting → unknown` have none, so no read can settle them.
WITH_ADMISSION = frozenset({"reply_timeout", "foreign_rows", "turn_lost"})
_READ = frozenset({"reply_timeout", "foreign_rows"})  # codes a readback may leave or recode

# (from, to) -> (the new codes admitted, the current codes admitted or `_ANY`). Plan §4.
_TABLE: dict[tuple[str, str], tuple[frozenset, frozenset | None]] = {
    ("queued", "submitting"): (_NONE, _ANY),
    ("queued", "failed"): (BEFORE_FRAME | {"chat_capacity", "profile_changed",
                                           "restart_not_sent"}, _ANY),
    ("submitting", "admitted"): (_NONE, _ANY),
    # `gateway_refused` here only for a reason of `PRE_ADMISSION_REFUSALS` (the caller's check).
    ("submitting", "failed"): (BEFORE_FRAME | {"gateway_refused"}, _ANY),
    ("submitting", "unknown"): (frozenset({"submit_lost", "gateway_refused",
                                           "restart_in_flight"}), _ANY),
    ("admitted", "answered"): (_NONE, _ANY),
    ("admitted", "failed_after_submit"): (_ENDS, _ANY),
    ("admitted", "cancelled"): (frozenset({"turn_interrupted"}), _ANY),
    ("admitted", "unknown"): (frozenset({"reply_timeout", "turn_lost", "foreign_rows"}), _ANY),
    ("failed", "queued"): (_NONE, _ANY),  # PR 4: retry
    # PR 4 (H4): only a code that holds an admission lets a read settle or resume the turn.
    ("unknown", "admitted"): (_NONE, _READ),  # readback resumes the wait
    ("unknown", "answered"): (_NONE, WITH_ADMISSION),
    ("unknown", "failed_after_submit"): (_ENDS, _READ),
    ("unknown", "cancelled"): (frozenset({"turn_interrupted"}), _READ),
    ("unknown", "unknown"): (frozenset({"turn_lost", "foreign_rows"}), _READ),  # a recoding
    ("unknown", "lost"): (_NONE, frozenset({"turn_lost"})),  # PR 4: resolve lost
    ("unknown", "abandoned"): (_NONE, _ANY),  # the gesture of 3c, from any code
}

# G11: the issue of a terminal receipt by its `outcome`; anything else is not an answer.
_OUTCOMES = {
    "completed": ("answered", None),
    "failed": ("failed_after_submit", "turn_failed"),
    "cancelled": ("cancelled", "turn_interrupted"),
    "interrupted": ("cancelled", "turn_interrupted"),
}
_UNKNOWN_OUTCOME = ("failed_after_submit", "turn_outcome_unknown")


def _name(value: str | None, known) -> str:
    """A state or code for an error message: only a name of the closed lists, never a value."""
    if value is None:
        return "nul"
    return value if value in known else "inconnu"


def check(source: str, target: str, code: str | None, *, current: str | None = None) -> None:
    """Refuse (`ValueError`) a transition from `source` (whose code is `current`) to `target`
    with the new `code` when the table does not hold it."""
    row = _TABLE.get((source, target))
    if row is not None:
        codes, currents = row
        if code in codes and (currents is _ANY or current in currents):
            return
    raise ValueError(
        f"transition refusée : {_name(source, STATES)} → {_name(target, STATES)} "
        f"({_name(code, CODES)}, depuis {_name(current, CODES)})")


def outcome(value: object) -> tuple[str, str | None]:
    """The state and code a terminal receipt with this `outcome` leads to (G11)."""
    return _OUTCOMES.get(value, _UNKNOWN_OUTCOME) if isinstance(value, str) else _UNKNOWN_OUTCOME
