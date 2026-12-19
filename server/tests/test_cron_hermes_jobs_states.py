"""What a job shows (Phase 4, PR A3a, plan C4, C5, C6): Hermes' effective state, the last
status, lateness, the Paris day, instants, the schedule, the order and the cut."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest
from cron_hermes_support import NOW, cron_dir, fake_secret, job, write_jobs

from nexus.cron_hermes import jobs_reader
from nexus.cron_hermes.jobs_reader import read_jobs
from nexus.secrets import redact


def _one(tmp_path, **fields) -> dict:
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(**fields)])
    [item] = read_jobs(folder, NOW).items
    return item


@pytest.mark.parametrize(("enabled", "paused_at", "state", "expected"), [
    (False, "2026-12-18T08:00:00+01:00", "scheduled", "paused"),
    (False, None, "scheduled", "scheduled"),
    (False, None, "", "paused"),
    (False, None, None, "paused"),
    (False, None, "paused", "paused"),
    (True, None, "paused", "scheduled"),
    (True, "2026-12-18T08:00:00+01:00", "scheduled", "scheduled"),
    (True, None, "", "scheduled"),
    (False, None, "error", "error"),
    (False, "2026-12-18T08:00:00+01:00", "completed", "completed"),
    (True, None, "error", "error"),
    (True, None, "scheduled", "scheduled"),
])
def test_the_effective_state_is_hermes_rule(tmp_path, enabled, paused_at, state, expected):
    item = _one(tmp_path, enabled=enabled, paused_at=paused_at, state=state)
    assert item["state"] == expected and item["state_raw"] is None


def test_a_state_outside_the_known_set_is_unknown_with_its_masked_raw_value(tmp_path):
    item = _one(tmp_path, state="bizarre")
    assert item["state"] == "unknown" and item["state_raw"] == "bizarre"
    long = _one(tmp_path, state="x" * 60 + fake_secret())
    assert long["state"] == "unknown" and len(long["state_raw"]) == 40
    assert fake_secret() not in long["state_raw"]


@pytest.mark.parametrize("enabled", ["true", 1, None, "absent"])
def test_a_non_boolean_enabled_is_unknown(tmp_path, enabled):
    fields = {} if enabled == "absent" else {"enabled": enabled}
    folder = cron_dir(tmp_path)
    body = job(**fields)
    if enabled == "absent":
        del body["enabled"]
    write_jobs(folder, [body])
    [item] = read_jobs(folder, NOW).items
    assert item["state"] == "unknown" and item["state_raw"] is None


def test_a_non_text_state_is_unknown(tmp_path):
    item = _one(tmp_path, state=5)
    assert item["state"] == "unknown" and item["state_raw"] is None


def test_the_value_of_paused_at_is_never_kept(tmp_path):
    item = _one(tmp_path, enabled=False, paused_at=fake_secret(), state="scheduled")
    assert item["state"] == "paused"
    assert fake_secret() not in repr(item)


def test_redact_keeps_every_cron_reference():
    """If `redact` ever masked a `hermes-cron:<12 hex>` reference, jobs would vanish silently."""
    rng = random.Random(20261219)
    for _ in range(2000):
        ref = "hermes-cron:" + "".join(rng.choice("0123456789abcdef") for _ in range(12))
        assert redact(ref)[0] == ref


@pytest.mark.parametrize(("value", "status", "raw"), [
    ("absent", None, None), (None, None, None), ("ok", "ok", None),
    ("delivery_queued", "delivery_queued", None), ("cancelled", "cancelled", None),
    ("zzz", "unknown", "zzz"), (7, "unknown", None),
])
def test_the_last_status_is_never_invented(tmp_path, value, status, raw):
    folder = cron_dir(tmp_path)
    body = job(last_status=value)
    if value == "absent":
        del body["last_status"]
    write_jobs(folder, [body])
    [item] = read_jobs(folder, NOW).items
    assert item["last_status"] == status and item["last_status_raw"] == raw


@pytest.mark.parametrize(("ago", "late"), [
    (timedelta(minutes=14, seconds=59), False), (timedelta(minutes=15), False),
    (timedelta(minutes=15, seconds=1), True), (timedelta(minutes=-5), False),
])
def test_late_is_more_than_fifteen_minutes_past(tmp_path, ago, late):
    item = _one(tmp_path, next_run_at=(NOW - ago).isoformat())
    assert item["late"] is late


@pytest.mark.parametrize(("enabled", "state"), [(False, "paused"), (True, "error"),
                                                (True, "completed")])
def test_only_a_scheduled_job_is_late(tmp_path, enabled, state):
    item = _one(tmp_path, enabled=enabled, state=state,
                next_run_at=(NOW - timedelta(days=1)).isoformat())
    assert item["late"] is False


@pytest.mark.parametrize("value", ["2026-12-20T08:00:00", "demain", "", 1766214000,
                                   "2026-12-20T08:00:00+01:00" + "0" * 50,
                                   "9999-12-31T23:00:00-02:00", "0001-01-01T00:00:00+02:00"])
def test_an_unreadable_instant_is_null_and_the_job_stays(tmp_path, value):
    item = _one(tmp_path, next_run_at=value, last_run_at=value)
    assert item["next_run_at"] is None and item["day"] is None and item["late"] is False
    assert item["last_run_at"] is None and item["ref"] == f"hermes-cron:{1:012x}"


@pytest.mark.parametrize(("instant", "day"), [
    ("2027-10-31T02:30:00+02:00", "2027-10-31"), ("2027-10-31T02:30:00+01:00", "2027-10-31"),
    ("2026-12-19T23:30:00+00:00", "2026-12-20"), ("2026-12-19T22:59:59+00:00", "2026-12-19"),
])
def test_the_day_is_the_paris_day(tmp_path, instant, day):
    item = _one(tmp_path, next_run_at=instant)
    assert item["day"] == day


@pytest.mark.parametrize(("schedule", "display", "kind", "shown"), [
    ({"kind": "interval", "display": "toutes les 30 min", "minutes": 30}, "absent", "interval",
     "toutes les 30 min"),
    ({"kind": "once", "display": "une fois", "run_at": "x"}, "le 20", "once", "le 20"),
    ({"kind": "lunaire", "display": "x"}, "absent", "unknown", "x"),
    ("cron", "absent", "unknown", None),
])
def test_the_schedule_shows_its_kind_and_display(tmp_path, schedule, display, kind, shown):
    folder = cron_dir(tmp_path)
    body = job(schedule=schedule, schedule_display=display)
    if display == "absent":
        del body["schedule_display"]
    write_jobs(folder, [body])
    [item] = read_jobs(folder, NOW).items
    assert item["schedule"] == {"kind": kind, "display": shown}


def test_the_order_is_next_run_then_ref_with_nulls_last(tmp_path):
    folder = cron_dir(tmp_path)
    at = "2026-12-20T08:00:00+01:00"
    write_jobs(folder, [job(3, next_run_at=None), job(2, next_run_at=at),
                        job(1, next_run_at="2026-12-20T07:30:00+00:00"),
                        job(4, next_run_at=at)])
    refs = [i["ref"][-1] for i in read_jobs(folder, NOW).items]
    assert refs == ["2", "4", "1", "3"]


def test_the_list_is_cut_at_two_hundred(tmp_path):
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(i) for i in range(1, 202)])
    result = read_jobs(folder, NOW)
    assert len(result.items) == 200 and result.total == 201 and result.truncated is True
    assert jobs_reader.ITEMS_MAX == 200


def test_an_item_has_its_fixed_keys_and_no_runs(tmp_path):
    item = _one(tmp_path)
    assert item == {
        "ref": f"hermes-cron:{1:012x}", "name": "Job 1", "state": "scheduled",
        "state_raw": None, "schedule": {"kind": "cron", "display": "tous les jours à 8 h"},
        "next_run_at": "2026-12-20T08:00:00+01:00", "day": "2026-12-20", "late": False,
        "last_run_at": "2026-12-19T08:00:00+01:00", "last_status": "ok",
        "last_status_raw": None, "last_error": None, "runs": None,
    }
