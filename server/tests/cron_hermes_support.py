"""Hermes cron files built at runtime under `tmp_path` (Phase 4, PR A3a, #260).

Never the real `%LOCALAPPDATA%\\hermes\\cron`: every test builds its own `cron` folder with the
shape of the A3a survey (plan §0). Fake secrets are built at runtime, never written literally.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from nexus.clock import TZ

NOW = datetime(2026, 12, 19, 10, tzinfo=TZ)
SECTION_KEYS = {"source", "measured_at", "checked_at", "state", "code", "stale", "window",
                "items", "total", "truncated", "skipped", "executions", "ticker"}
ITEM_KEYS = {"ref", "name", "state", "state_raw", "schedule", "next_run_at", "day", "late",
             "last_run_at", "last_status", "last_status_raw", "last_error", "runs"}
EXECUTIONS_OFF = {"state": "disabled", "code": "executions_not_read", "covered_since": None,
                  "complete": False}


def fake_secret() -> str:
    return "ghp_" + "A" * 36


def cron_dir(tmp_path: Path) -> Path:
    path = tmp_path / "hermes" / "cron"
    path.mkdir(parents=True, exist_ok=True)
    return path


def job(index: int = 1, **fields) -> dict:
    """One job with every key of the survey, values invented; `fields` replace or add keys."""
    body = {
        "id": f"{index:012x}", "name": f"Job {index}", "enabled": True, "state": "scheduled",
        "schedule": {"kind": "cron", "display": "0 8 * * *", "expr": "0 8 * * *"},
        "schedule_display": "tous les jours à 8 h",
        "next_run_at": "2026-12-20T08:00:00+01:00", "created_at": "2026-12-01T08:00:00+01:00",
        "failure_streak": 0, "last_error": None, "prompt": "Résume la journée",
        "deliver": "local", "skills": [], "repeat": {"times": None, "completed": 3},
        "no_agent": False, "base_url": None, "paused_reason": None,
        "last_delivery_error": None, "last_delivery_unverified": False, "workdir": None,
        "last_run_at": "2026-12-19T08:00:00+01:00", "last_status": "ok", "paused_at": None,
    }
    body.update(fields)
    return body


def write_jobs(folder: Path, jobs: list | None = None, **top) -> Path:
    document = {"jobs": [job()] if jobs is None else jobs,
                "updated_at": "2026-12-19T08:00:01+01:00", **top}
    return write_raw(folder, json.dumps(document, ensure_ascii=False).encode("utf-8"))


def write_raw(folder: Path, data: bytes, name: str = "jobs.json") -> Path:
    path = folder / name
    path.write_bytes(data)
    return path


def write_ticker(folder: Path, heartbeat: bytes | None = b"1766134800.25 4242",
                 last_success: bytes | None = b"1766134790.5") -> None:
    for name, data in (("ticker_heartbeat", heartbeat), ("ticker_last_success", last_success)):
        if data is not None:
            (folder / name).write_bytes(data)


def stat_calls(monkeypatch, root: Path) -> list[str]:
    """Every `os.lstat`, `os.stat` and `os.open` on a path under `root` (strings recorded)."""
    seen: list[str] = []
    marker = os.path.normcase(str(root))
    for name in ("lstat", "stat", "open"):
        real = getattr(os, name)

        def spy(path, *args, _real=real, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.path.normcase(
                    os.fspath(path)).startswith(marker):
                seen.append(os.fspath(path))
            return _real(path, *args, **kwargs)

        monkeypatch.setattr(os, name, spy)
    return seen
