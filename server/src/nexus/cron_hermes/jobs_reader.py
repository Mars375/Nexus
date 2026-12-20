"""`jobs.json`, decoded through a whitelist (plan A3a C3, C4, C5, C6, C9; spec I9).

The decoder's `object_pairs_hook` keeps, in every object, only the whitelisted names with the
expected type: a prompt, a script, a delivery target or any unknown key is decoded by `json` and
dropped at once, never held in a returned object. `paused_at` is reduced to a boolean there.
Then each job gives one item: Hermes' `effective_job_state`, a `last_status` never invented,
masked and cut texts, instants with an offset or null, the 15-minute lateness rule.

Failures are `JobsFailed` with a fixed code, raised outside any `except` block: the decoding
exceptions carry the document (`JSONDecodeError.doc`, `UnicodeDecodeError.object`) and must
not be chained, logged nor kept.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nexus.cron_hermes.files import CronFileError, read_capped
from nexus.planning.window import paris_day, utc
from nexus.secrets import redact

JOBS_FILE = "jobs.json"
SIZE_MAX = 4 * 1024 * 1024
ITEMS_MAX = 200  # read at each call
NAME_MAX, DISPLAY_MAX, ERROR_MAX, RAW_MAX, INSTANT_MAX = 120, 120, 300, 40, 40
LATE_AFTER = timedelta(minutes=15)  # Hermes' grace: exactly 15 minutes is not late
STATES = frozenset({"scheduled", "paused", "completed", "error"})
KINDS = frozenset({"cron", "interval", "once"})
# Values seen in Hermes' code at the A3a survey (plan §0); any other one is `unknown`.
LAST_STATUSES = frozenset({"ok", "error", "delivery_failed", "delivery_queued", "cancelled",
                           "ambiguous", "queued", "suppressed", "transferred"})
_ID = re.compile(r"[0-9a-f]{12}")
_SURROGATE = re.compile("[\ud800-\udfff]")


class _Invalid:
    """A whitelisted key whose value has another type: shown as `unknown`, its value dropped."""


INVALID = _Invalid()
_TEXT_OR_NULL = (str, type(None))
# name -> admitted types; a value of another type is dropped, or replaced by INVALID when the
# state depends on it. Shared by every object level (top, job, schedule).
WHITELIST: dict[str, tuple[type, ...]] = {
    "jobs": (list,), "updated_at": (str,), "id": (str,), "name": (str,),
    "enabled": (bool,), "state": _TEXT_OR_NULL, "schedule": (dict,),
    "schedule_display": (str,), "next_run_at": (str,), "last_run_at": (str,),
    "last_status": _TEXT_OR_NULL, "last_error": (str,), "kind": (str,), "display": (str,),
}
_MARKED_INVALID = frozenset({"enabled", "state", "last_status"})


class JobsFailed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class JobsRead:
    items: list[dict]
    total: int
    truncated: bool
    skipped: int


def keep_whitelisted(pairs: list[tuple[str, object]]) -> dict:
    kept: dict[str, object] = {}
    for key, value in pairs:
        if key == "paused_at":
            kept[key] = bool(value)  # presence only: the value is never held
        elif key in WHITELIST:
            if isinstance(value, WHITELIST[key]):
                kept[key] = value
            elif key in _MARKED_INVALID:
                kept[key] = INVALID
    return kept


def _refuse_constant(_name: str) -> object:
    raise ValueError  # NaN, Infinity, -Infinity


def _decode(raw: bytes) -> dict | None:
    """The filtered document, or None; no decoding exception leaves this function."""
    failed = False
    try:
        text = raw.decode("utf-8")  # strict; `json.loads(bytes)` would accept a BOM or UTF-16
    except UnicodeDecodeError:
        failed = True
    if failed:
        return None
    try:
        document = json.loads(text, object_pairs_hook=keep_whitelisted,
                              parse_constant=_refuse_constant)
    except (ValueError, RecursionError):
        failed = True
    del text
    if failed or not isinstance(document, dict) or not isinstance(document.get("jobs"), list):
        return None
    return document


def _no_hook() -> None:
    return None


# Called between the first invalid read and the second (the tests repair the file there).
between_reads: Callable[[], None] = _no_hook

_FILE_CODES = {"missing": "jobs_missing", "refused": "jobs_refused",
               "too_large": "jobs_too_large", "unreadable": "jobs_unreadable"}


def _read_raw(folder: Path) -> bytes:
    code = None
    try:
        return read_capped(folder, JOBS_FILE, SIZE_MAX)
    except CronFileError as exc:
        code = _FILE_CODES[exc.kind]
    raise JobsFailed(code)


def read_jobs(folder: Path, measured: datetime) -> JobsRead:
    """Every job of `folder/jobs.json` as an item, or `JobsFailed`. An invalid document is read
    once more at once: Hermes may have been seen halfway through an in-place rewrite."""
    document = _decode(_read_raw(folder))
    if document is None:
        between_reads()
        document = _decode(_read_raw(folder))
    if document is None:
        raise JobsFailed("jobs_invalid")
    items: list[tuple[tuple, dict]] = []
    seen: set[str] = set()
    skipped = 0
    for job in document["jobs"]:
        job_id = job.get("id") if isinstance(job, dict) else None
        if not isinstance(job_id, str) or not _ID.fullmatch(job_id) or job_id in seen:
            skipped += 1
            continue
        seen.add(job_id)
        item = _item(job, job_id, measured)
        items.append((_order(item), item))
    items.sort(key=lambda pair: pair[0])
    limit = ITEMS_MAX
    return JobsRead([item for _, item in items[:limit]], len(items), len(items) > limit,
                    skipped)


def _order(item: dict) -> tuple:
    at = item["next_run_at"]
    return (0, utc(datetime.fromisoformat(at)), item["ref"]) if at else (1, None, item["ref"])


def _masked(value: object, limit: int) -> str | None:
    """Masked first, then cut: a cut first could split a secret so that it no longer matches.
    A lone surrogate (`\\ud800` decoded by `json`) cannot be encoded in UTF-8 and would fail the
    whole answer: it becomes U+FFFD first."""
    if not isinstance(value, str):
        return None
    return redact(_SURROGATE.sub("\ufffd", value))[0][:limit]


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > INSTANT_MAX:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return None
        utc(parsed)  # an extreme offset overflows here, not later in the answer
        paris_day(parsed)
    except (ValueError, OverflowError):
        return None
    return parsed


def effective_state(enabled: bool, stored: str | None, paused_mark: bool) -> str:
    """Hermes' `effective_job_state`, as is (the types are checked by the caller)."""
    stored = stored or ""
    if stored in ("completed", "error"):
        return stored
    if not stored:
        return "scheduled" if enabled else "paused"
    if not enabled:
        return "paused" if paused_mark or stored == "paused" else stored
    return "scheduled" if paused_mark or stored == "paused" else stored


def _state(job: dict) -> tuple[str, str | None]:
    enabled, stored = job.get("enabled", INVALID), job.get("state")
    if type(enabled) is not bool or not isinstance(stored, (str, type(None))):
        return "unknown", None
    state = effective_state(enabled, stored, job.get("paused_at") is True)
    if state in STATES:
        return state, None
    return "unknown", _masked(stored, RAW_MAX)


def _last_status(value: object) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if isinstance(value, str) and value in LAST_STATUSES:
        return value, None
    return "unknown", _masked(value, RAW_MAX)


def _schedule(job: dict) -> dict:
    schedule = job.get("schedule")
    schedule = schedule if isinstance(schedule, dict) else {}
    kind = schedule.get("kind")
    display = job.get("schedule_display")
    display = display if isinstance(display, str) else schedule.get("display")
    return {"kind": kind if kind in KINDS else "unknown",
            "display": _masked(display, DISPLAY_MAX)}


def _item(job: dict, job_id: str, measured: datetime) -> dict:
    state, state_raw = _state(job)
    next_run = _instant(job.get("next_run_at"))
    last_run = _instant(job.get("last_run_at"))
    last_status, last_status_raw = _last_status(job.get("last_status"))
    late = (state == "scheduled" and next_run is not None
            and utc(measured) - utc(next_run) > LATE_AFTER)
    return {
        "ref": f"hermes-cron:{job_id}", "name": _masked(job.get("name"), NAME_MAX),
        "state": state, "state_raw": state_raw, "schedule": _schedule(job),
        "next_run_at": next_run.isoformat() if next_run else None,
        "day": paris_day(next_run) if next_run else None, "late": late,
        "last_run_at": last_run.isoformat() if last_run else None,
        "last_status": last_status, "last_status_raw": last_status_raw,
        "last_error": _masked(job.get("last_error"), ERROR_MAX),
        "runs": None,  # executions.db is not read in A3a (ADR-028 addendum, C7 option b)
    }
