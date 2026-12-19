"""The Planning window in Paris days (Phase 4, ADR-028 I7; plan A2a P1): the default day comes
from the one clock reading, the bounds are included then excluded, and a day lasts 23 or 25 hours
across the clock changes of 2026-10-25, 2027-03-28 and 2027-10-31."""

from datetime import UTC, datetime, timedelta

import pytest
from planning_support import freeze, kinds_refs, new_task, planning

from nexus.clock import TZ


def window(body: dict) -> dict:
    assert body["tasks"]["window"] == body["asks"]["window"]
    return body["tasks"]["window"]


def test_the_default_window_is_fourteen_days_from_the_paris_day_of_the_clock(client, monkeypatch):
    # 23:30 UTC on the 19th is already the 20th in Paris: the day comes from the frozen clock.
    freeze(monkeypatch, datetime(2026, 12, 19, 23, 30, tzinfo=UTC))
    w = window(planning(client))
    assert w == {"from": "2026-12-20", "days": 14,
                 "start": "2026-12-20T00:00:00+01:00", "end": "2027-01-03T00:00:00+01:00"}


def test_start_is_included_and_end_excluded(client, monkeypatch):
    freeze(monkeypatch, datetime(2026, 12, 1, 8, tzinfo=TZ))
    start = datetime(2026, 12, 19, tzinfo=TZ)
    first = new_task(client, "Au début", due_at=start)
    new_task(client, "À la fin", due_at=start + timedelta(days=7))
    last = new_task(client, "Juste avant la fin",
                    due_at=start + timedelta(days=7) - timedelta(microseconds=1))
    new_task(client, "Juste avant le début", due_at=start - timedelta(microseconds=1))

    items = planning(client, **{"from": "2026-12-19", "days": 7})["tasks"]["items"]

    assert kinds_refs(items) == [("due", first), ("due", last)]


def test_an_instant_given_with_another_offset_is_normalised(client, monkeypatch):
    freeze(monkeypatch, datetime(2026, 12, 1, 8, tzinfo=TZ))
    # 18:30 in New York on the 19th is 00:30 on the 20th in Paris.
    ref = new_task(client, "Décalage", due_at=datetime.fromisoformat("2026-12-19T18:30:00-05:00"))

    on_19 = planning(client, **{"from": "2026-12-19", "days": 1})["tasks"]["items"]
    on_20 = planning(client, **{"from": "2026-12-20", "days": 1})["tasks"]["items"]

    assert on_19 == []
    assert kinds_refs(on_20) == [("due", ref)]
    assert on_20[0]["at"] == "2026-12-20T00:30:00+01:00" and on_20[0]["day"] == "2026-12-20"


@pytest.mark.parametrize(("day", "hours"), [
    ("2026-10-25", 25), ("2027-03-28", 23), ("2027-10-31", 25), ("2026-12-19", 24),
])
def test_a_day_lasts_23_or_25_hours_across_a_clock_change(client, monkeypatch, day, hours):
    freeze(monkeypatch, datetime(2026, 1, 1, tzinfo=TZ))
    w = window(planning(client, **{"from": day, "days": 1}))
    start, end = datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"])
    assert (end - start) == timedelta(hours=hours)
    assert start.astimezone(TZ).hour == 0 and end.astimezone(TZ).hour == 0


def test_the_repeated_hour_of_2027_10_31_falls_in_that_day_once_each(client, monkeypatch):
    freeze(monkeypatch, datetime(2027, 10, 1, tzinfo=TZ))
    # Both 02:30 of that night: before (+02:00) and after (+01:00) the change.
    first = new_task(client, "02:30 été",
                     due_at=datetime.fromisoformat("2027-10-31T02:30:00+02:00"))
    second = new_task(client, "02:30 hiver",
                      due_at=datetime.fromisoformat("2027-10-31T02:30:00+01:00"))

    body = planning(client, **{"from": "2027-10-25", "days": 14})
    items = body["tasks"]["items"]

    assert kinds_refs(items) == [("due", first), ("due", second)]
    assert {item["day"] for item in items} == {"2027-10-31"}
    on_30 = planning(client, **{"from": "2027-10-30", "days": 1})["tasks"]["items"]
    on_1 = planning(client, **{"from": "2027-11-01", "days": 1})["tasks"]["items"]
    assert on_30 == [] and on_1 == []


def test_the_short_day_of_2027_03_28(client, monkeypatch):
    freeze(monkeypatch, datetime(2027, 3, 1, tzinfo=TZ))
    late = new_task(client, "23:30", due_at=datetime.fromisoformat("2027-03-28T23:30:00+02:00"))
    early = new_task(client, "01:30", due_at=datetime.fromisoformat("2027-03-28T01:30:00+01:00"))
    next_day = new_task(client, "Lendemain", due_at=datetime(2027, 3, 29, tzinfo=TZ))

    items = planning(client, **{"from": "2027-03-28", "days": 1})["tasks"]["items"]

    assert kinds_refs(items) == [("due", early), ("due", late)]
    assert next_day not in [ref for _kind, ref in kinds_refs(items)]


def test_a_window_in_the_future_starts_at_its_day(client, monkeypatch):
    freeze(monkeypatch, datetime(2026, 12, 19, 10, tzinfo=TZ))
    soon = new_task(client, "Demain", due_at=datetime(2026, 12, 20, 9, tzinfo=TZ))
    later = new_task(client, "Plus tard", due_at=datetime(2027, 1, 10, 9, tzinfo=TZ))

    items = planning(client, **{"from": "2027-01-05", "days": 7})["tasks"]["items"]

    assert kinds_refs(items) == [("due", later)]
    assert soon not in str(items)
