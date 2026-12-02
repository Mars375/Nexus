"""The cursor decision of a `.jsonl.zst` (plan PR 3 §2.4): decompressed offsets never compared to
a compressed size, a changed file read again from 0, and a quiet period before any read."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nexus.conversations.cursor_rules import Plan, Policy, plan, plan_zst
from nexus.conversations.models import CURSOR_STATES, ConversationCursor
from nexus.conversations.paths import Candidate

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
POLICY = Policy.at(NOW, since_days=31, retention_days=31, quiet_seconds=600)
RET = POLICY.retention_start
FROM_ZERO = Plan("read", covered_since=RET)
OLD = NOW - timedelta(days=40)
HOUR_AGO = NOW - timedelta(hours=1)


def candidate(*, size=1000, mtime=HOUR_AGO, ident=(1, 2)) -> Candidate:
    return Candidate("2026/11/27/r.jsonl.zst", Path("r"), ident, size,
                     int(mtime.timestamp() * 1e9))


def cursor(state="partial", *, size=1000, mtime=HOUR_AGO, file_id="1:2", offset=5000,
           covered=RET) -> ConversationCursor:
    return ConversationCursor(
        source="codex", path_key="2026/11/27/r.jsonl.zst", file_id=file_id, size=size,
        mtime_ns=int(mtime.timestamp() * 1e9), byte_offset=offset, head_sha256="0" * 64,
        covered_since=covered, state=state, updated_at=NOW)


def test_a_partial_read_resumes_past_the_compressed_size():
    assert plan_zst(cursor("partial", offset=5000), candidate(size=1000), POLICY) == Plan(
        "read", 5000, False, RET, True)
    # The rule of the plain files reads it again from 0 at every pass.
    assert plan(cursor("partial", offset=5000), candidate(size=1000), POLICY) == FROM_ZERO


def test_an_unchanged_skip_past_the_compressed_size_is_resumed_not_skipped():
    skip = cursor("skipping", size=5000, offset=5000)
    assert plan_zst(skip, candidate(size=5000), POLICY) == Plan("read", 5000, True, RET, True)
    # The rule of the plain files would skip it for good.
    assert plan(skip, candidate(size=5000), POLICY) == Plan("skip")


@pytest.mark.parametrize("change", [{"size": 1500}, {"mtime": HOUR_AGO - timedelta(minutes=1)},
                                    {"ident": (1, 3)}])
@pytest.mark.parametrize("state", ["partial", "skipping", "ok", "too_large", "unreadable"])
def test_any_change_reads_from_zero(change, state):
    assert plan_zst(cursor(state), candidate(**change), POLICY) == FROM_ZERO


@pytest.mark.parametrize("state", ["ok", "too_large", "unreadable"])
def test_an_unchanged_finished_file_is_skipped(state):
    assert plan_zst(cursor(state), candidate(), POLICY) == Plan("skip")


@pytest.mark.parametrize("state", ["partial", "skipping", "ok", "too_large", "unreadable"])
def test_a_covered_since_more_recent_than_the_threshold_reads_from_zero(state):
    assert plan_zst(cursor(state, covered=RET + timedelta(days=1)), candidate(),
                    POLICY) == FROM_ZERO
    assert plan_zst(cursor(state, covered=None), candidate(), POLICY) == FROM_ZERO


def test_a_too_large_file_covered_at_the_threshold_is_skipped():
    assert plan_zst(cursor("too_large", covered=RET), candidate(), POLICY) == Plan("skip")


def test_outside_the_window_without_cursor_it_is_marked_old():
    assert plan_zst(None, candidate(mtime=OLD), POLICY) == Plan("mark_old")
    assert plan_zst(cursor("skipped_old", covered=None), candidate(mtime=OLD),
                    POLICY) == Plan("mark_old")
    assert plan_zst(None, candidate(), POLICY) == FROM_ZERO


@pytest.mark.parametrize(("age", "action"), [
    (timedelta(minutes=5), "wait"), (timedelta(minutes=11), "read"),
    (-timedelta(days=1), "wait"),  # a future mtime waits
])
def test_the_quiet_period(age, action):
    assert plan_zst(None, candidate(mtime=NOW - age), POLICY).action == action
    resumed = plan_zst(cursor("partial", mtime=NOW - age), candidate(mtime=NOW - age), POLICY)
    assert resumed.action == action


def test_a_skip_is_never_turned_into_a_wait():
    recent = NOW - timedelta(minutes=1)
    assert plan_zst(cursor("ok", mtime=recent), candidate(mtime=recent), POLICY) == Plan("skip")


def test_without_a_quiet_period_a_recent_file_is_read():
    policy = Policy.at(NOW, since_days=31, retention_days=31)
    assert plan_zst(None, candidate(mtime=NOW - timedelta(minutes=1)), policy) == Plan(
        "read", covered_since=policy.retention_start)


PARIS = ZoneInfo("Europe/Paris")


def test_the_quiet_period_counts_real_minutes_in_the_fall_back_hour():
    now = datetime(2026, 10, 25, 2, 15, tzinfo=PARIS, fold=1)  # 01:15Z
    paris = Policy.at(now, since_days=31, retention_days=31, quiet_seconds=600)
    utc = Policy.at(now.astimezone(UTC), since_days=31, retention_days=31, quiet_seconds=600)
    for minutes in (5, 11, 65):
        modified = candidate(mtime=now.astimezone(UTC) - timedelta(minutes=minutes))
        assert plan_zst(None, modified, paris) == plan_zst(None, modified, utc)
    recent = candidate(mtime=now.astimezone(UTC) - timedelta(minutes=5))
    assert plan_zst(None, recent, paris).action == "wait"


def test_every_state_of_the_model_is_handled():
    for state in CURSOR_STATES:
        assert plan_zst(cursor(state), candidate(), POLICY).action in ("skip", "read")
