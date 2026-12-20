"""The `cron` section of `GET /api/planning` (Phase 4, PR A3a, plan C11 to C14): its shape, the
30 s cache, the stale last read, the lock, and what it never does (spawn, write, open
`executions.db`, answer an agent)."""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import subprocess
import threading
from datetime import datetime, timedelta

import pytest
from conftest import ActorClient, tailscale_json
from conversations_support import junction, needs_windows, symlink_or_skip
from cron_hermes_support import (
    EXECUTIONS_OFF,
    ITEM_KEYS,
    NOW,
    SECTION_KEYS,
    cron_dir,
    fake_secret,
    job,
    stat_calls,
    write_jobs,
    write_raw,
    write_ticker,
)
from planning_support import freeze, planning
from sqlalchemy import func, select

from nexus import live
from nexus.app import create_app
from nexus.config import Settings
from nexus.cron_hermes import section as cron_section
from nexus.cron_hermes.section import CronReader
from nexus.cron_hermes.settings import CronSettings
from nexus.models import Event
from nexus.planning.window import window_of

TICKER_OFF = {"heartbeat_at": None, "last_success_at": None}
WINDOW = window_of(None, 14, NOW).shown()


@pytest.fixture
def folder(tmp_path):
    path = cron_dir(tmp_path)
    write_jobs(path)
    return path


@pytest.fixture
def settings(tmp_path, folder):
    return Settings(data_dir=tmp_path / "data", cron=CronSettings(hermes_dir=folder))


@pytest.fixture
def client(settings):
    with ActorClient(create_app(settings, nodes_runner=tailscale_json)) as client:
        yield client


def _plain_client(tmp_path):
    return ActorClient(create_app(Settings(data_dir=tmp_path / "plain"),
                                  nodes_runner=tailscale_json))


def test_without_the_setting_the_section_is_disabled_and_nothing_is_opened(tmp_path,
                                                                          monkeypatch):
    seen = stat_calls(monkeypatch, tmp_path / "hermes")
    freeze(monkeypatch, NOW)
    with _plain_client(tmp_path) as plain:
        body = planning(plain)
    assert list(body) == ["tasks", "asks", "cron"]
    assert body["cron"] == {
        "source": "hermes-cron", "measured_at": NOW.isoformat(), "checked_at": NOW.isoformat(),
        "state": "disabled", "code": None, "stale": False, "window": WINDOW, "items": [],
        "total": 0, "truncated": False, "skipped": 0, "executions": EXECUTIONS_OFF,
        "ticker": TICKER_OFF,
    }
    assert seen == []


def test_a_read_section_has_its_exact_shape(client, folder, monkeypatch):
    write_ticker(folder)
    freeze(monkeypatch, NOW)
    cron = planning(client)["cron"]
    assert set(cron) == SECTION_KEYS
    assert {k: cron[k] for k in ("source", "measured_at", "checked_at", "state", "code",
                                 "stale", "window", "total", "truncated", "skipped",
                                 "executions")} == {
        "source": "hermes-cron", "measured_at": NOW.isoformat(),
        "checked_at": NOW.isoformat(), "state": "ok", "code": None, "stale": False,
        "window": WINDOW, "total": 1, "truncated": False, "skipped": 0,
        "executions": EXECUTIONS_OFF}
    assert set(cron["items"][0]) == ITEM_KEYS and cron["items"][0]["runs"] is None
    assert cron["ticker"]["heartbeat_at"] is not None


def test_the_files_are_read_at_most_once_per_thirty_seconds(client, folder, monkeypatch):
    seen = stat_calls(monkeypatch, folder)
    freeze(monkeypatch, NOW)
    first = planning(client)["cron"]
    after_first = len(seen)
    assert after_first > 0
    freeze(monkeypatch, NOW + timedelta(seconds=30))
    cached = planning(client)["cron"]
    assert len(seen) == after_first
    assert cached["measured_at"] == first["measured_at"]
    assert cached["checked_at"] == (NOW + timedelta(seconds=30)).isoformat()
    freeze(monkeypatch, NOW + timedelta(seconds=30, microseconds=1))
    again = planning(client)["cron"]
    assert len(seen) > after_first
    assert again["measured_at"] == (NOW + timedelta(seconds=30, microseconds=1)).isoformat()


def test_a_broken_file_serves_the_last_good_read_as_stale(client, folder, monkeypatch, caplog):
    freeze(monkeypatch, NOW)
    good = planning(client)["cron"]
    write_raw(folder, b'{"jobs": [' + fake_secret().encode())
    later = NOW + timedelta(seconds=31)
    freeze(monkeypatch, later)
    with caplog.at_level(logging.DEBUG):
        stale = planning(client)["cron"]
    assert stale["state"] == "unknown" and stale["code"] == "jobs_invalid"
    assert stale["stale"] is True and stale["items"] == good["items"]
    assert stale["measured_at"] == NOW.isoformat()
    assert stale["checked_at"] == later.isoformat()
    assert fake_secret() not in caplog.text
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.cron_hermes"]
    assert lines == ["cron : jobs_invalid"]
    write_jobs(folder, [job(), job(2)])
    freeze(monkeypatch, later + timedelta(seconds=31))
    repaired = planning(client)["cron"]
    assert repaired["state"] == "ok" and repaired["stale"] is False and repaired["total"] == 2


def test_a_failure_without_a_good_read_is_empty_and_not_stale(client, folder, monkeypatch):
    write_raw(folder, b"{")
    freeze(monkeypatch, NOW)
    cron = planning(client)["cron"]
    assert cron["state"] == "unknown" and cron["code"] == "jobs_invalid"
    assert cron["stale"] is False and cron["items"] == [] and cron["total"] == 0
    assert cron["measured_at"] == cron["checked_at"] == NOW.isoformat()
    assert cron["executions"] == EXECUTIONS_OFF and cron["ticker"] == TICKER_OFF


@pytest.mark.parametrize(("change", "state", "code"), [
    ("missing_jobs", "unavailable", "jobs_missing"),
    ("missing_dir", "unavailable", "cron_dir_missing"),
    ("file_dir", "unavailable", "cron_dir_refused"),
    ("too_large", "unknown", "jobs_too_large"),
    ("refused", "unknown", "jobs_refused"),
])
def test_each_failure_has_its_state_and_code(client, folder, monkeypatch, change, state, code):
    (folder / "jobs.json").unlink()
    if change == "missing_dir":
        folder.rmdir()
    elif change == "file_dir":
        folder.rmdir()
        folder.write_text("x", encoding="utf-8")
    elif change == "too_large":
        write_raw(folder, b" " * (4 * 1024 * 1024 + 1))
    elif change == "refused":
        (folder / "jobs.json").mkdir()
    freeze(monkeypatch, NOW)
    cron = planning(client)["cron"]
    assert (cron["state"], cron["code"]) == (state, code)


def test_tasks_and_asks_answer_when_cron_is_unknown(client, folder, monkeypatch):
    write_raw(folder, b"{")
    body = planning(client)
    assert body["tasks"]["state"] == "ok" and body["asks"]["state"] == "ok"
    assert body["cron"]["state"] == "unknown"


def test_two_simultaneous_reads_read_the_files_once(folder, monkeypatch):
    reader = CronReader(folder)
    seen = stat_calls(monkeypatch, folder)
    barrier = threading.Barrier(2)
    answers = []

    def ask():
        barrier.wait()
        answers.append(reader.section(NOW, window_of(None, 14, NOW)))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    jobs_opens = [p for p in seen if p.endswith("jobs.json")]
    assert len(jobs_opens) == 2  # one lstat and one open, by one reader only
    assert [a["state"] for a in answers] == ["ok", "ok"]


def test_an_unexpected_error_is_a_bug_not_a_section(client, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("bogue")

    monkeypatch.setattr(cron_section, "read_jobs", broken)
    with pytest.raises(RuntimeError):
        client.get("/api/planning")


def test_an_os_error_inside_the_reader_is_caught(client, monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise PermissionError(13, "refusé", fake_secret())

    monkeypatch.setattr(cron_section, "read_jobs", broken)
    with caplog.at_level(logging.DEBUG):
        cron = planning(client)["cron"]
    assert (cron["state"], cron["code"]) == ("unknown", "jobs_unreadable")
    assert fake_secret() not in caplog.text
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.cron_hermes"]
    assert lines == ["cron : jobs_unreadable (PermissionError)"]


def test_an_agent_is_refused_before_any_file_is_read(client, folder, monkeypatch):
    seen = stat_calls(monkeypatch, folder)
    res = client.get("/api/planning", headers=client.headers_for("helios"))
    assert res.status_code == 403 and seen == []


def test_the_answer_is_not_stored(client):
    res = client.get("/api/planning")
    assert res.status_code == 200 and res.headers["Cache-Control"] == "no-store"


def test_no_process_is_started(client, monkeypatch):
    def refused(*_args, **_kwargs):
        pytest.fail("process started")

    monkeypatch.setattr(subprocess, "Popen", refused)
    if hasattr(os, "startfile"):
        monkeypatch.setattr(os, "startfile", refused)
    assert planning(client)["cron"]["state"] == "ok"


def test_reading_writes_nothing_in_nexus(client):
    with client.app.state.sessionmaker() as session:
        before = (session.scalar(select(func.count()).select_from(Event)),
                  live.current_cursor(session))
    planning(client)
    with client.app.state.sessionmaker() as session:
        after = (session.scalar(select(func.count()).select_from(Event)),
                 live.current_cursor(session))
    assert after == before


def _wal_base(folder) -> None:
    connection = sqlite3.connect(folder / "executions.db")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE executions (id TEXT PRIMARY KEY, job_id TEXT, "
                       "status TEXT, error TEXT)")
    connection.execute("INSERT INTO executions VALUES ('e1', ?, 'failed', ?)",
                       (f"{1:012x}", fake_secret()))
    connection.commit()
    connection.close()


def test_executions_db_is_never_opened_nor_stat(client, folder, monkeypatch):
    _wal_base(folder)
    base = folder / "executions.db"
    before = (hashlib.sha256(base.read_bytes()).hexdigest(), os.stat(base).st_mtime_ns)
    seen = stat_calls(monkeypatch, folder)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: pytest.fail("connect"))
    cron = planning(client)["cron"]
    assert cron["executions"] == EXECUTIONS_OFF
    assert not [p for p in seen if "executions.db" in p]
    assert (hashlib.sha256(base.read_bytes()).hexdigest(), os.stat(base).st_mtime_ns) == before
    assert sorted(p.name for p in folder.iterdir()) == ["executions.db", "jobs.json"]
    assert fake_secret() not in str(cron)


def test_the_cache_age_ignores_the_repeated_hour_of_the_autumn_change(client, folder, monkeypatch):
    """One hour apart (fold 0 then 1): a wall-clock subtraction would call it 10 s."""
    from zoneinfo import ZoneInfo

    paris = ZoneInfo("Europe/Paris")
    seen = stat_calls(monkeypatch, folder)
    freeze(monkeypatch, datetime(2027, 10, 31, 2, 30, 0, tzinfo=paris, fold=0))
    planning(client)
    after_first = len(seen)
    freeze(monkeypatch, datetime(2027, 10, 31, 2, 30, 10, tzinfo=paris, fold=1))
    planning(client)
    assert len(seen) > after_first


def test_an_older_request_arriving_late_serves_the_cache(folder, monkeypatch):
    """A request measured before the cached read reaches the reader after it (PR 267)."""
    reader = CronReader(folder)
    seen = stat_calls(monkeypatch, folder)
    newer = reader.section(NOW + timedelta(seconds=1), window_of(None, 14, NOW))
    after_first = len(seen)
    older = reader.section(NOW, window_of(None, 14, NOW))
    assert len(seen) == after_first
    assert older["measured_at"] == newer["measured_at"] == (NOW + timedelta(seconds=1)).isoformat()
    assert older["checked_at"] == NOW.isoformat() and older["state"] == "ok"
    later = reader.section(NOW + timedelta(seconds=31), window_of(None, 14, NOW))
    assert later["measured_at"] == (NOW + timedelta(seconds=1)).isoformat()
    assert len(seen) == after_first
    reader.section(NOW + timedelta(seconds=31, microseconds=1), window_of(None, 14, NOW))
    assert len(seen) > after_first


def _swap_for_link(folder, outside, make_link):
    """`folder` replaced by a link to `outside` once the folder has been checked."""
    real = cron_section.read_jobs

    def swapped(path, measured):
        folder.rename(folder.with_name("cron-ancien"))
        make_link(folder, outside)
        return real(path, measured)

    return swapped


@needs_windows
def test_a_folder_swapped_for_a_junction_during_the_read_is_refused(folder, tmp_path,
                                                                     monkeypatch):
    outside = cron_dir(tmp_path / "ailleurs")
    write_jobs(outside, [job(), job(2)])
    monkeypatch.setattr(cron_section, "read_jobs",
                        _swap_for_link(folder, outside, junction))
    answer = CronReader(folder).section(NOW, window_of(None, 14, NOW))
    assert (answer["state"], answer["code"]) == ("unavailable", "cron_dir_refused")
    assert answer["items"] == [] and answer["total"] == 0


def test_a_folder_swapped_for_a_symlink_during_the_read_is_refused(folder, tmp_path,
                                                                    monkeypatch):
    outside = cron_dir(tmp_path / "ailleurs")
    write_jobs(outside, [job(), job(2)])

    def link(at, target):
        symlink_or_skip(at, target, directory=True)

    monkeypatch.setattr(cron_section, "read_jobs", _swap_for_link(folder, outside, link))
    answer = CronReader(folder).section(NOW, window_of(None, 14, NOW))
    assert (answer["state"], answer["code"]) == ("unavailable", "cron_dir_refused")
    assert answer["items"] == []
