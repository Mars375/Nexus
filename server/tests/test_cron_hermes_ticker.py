"""The scheduler's heartbeat (Phase 4, PR A3a, plan C10): two instants, never the pid, never a
verdict; anything outside the exact shape is null."""

from __future__ import annotations

from datetime import datetime

import pytest
from conversations_support import symlink_or_skip
from cron_hermes_support import cron_dir, write_ticker

from nexus.clock import TZ
from nexus.cron_hermes.ticker import read_ticker


def test_the_exact_shapes_are_read(tmp_path):
    folder = cron_dir(tmp_path)
    write_ticker(folder, b"1766134800.25 4242", b"1766134790.5\n")
    ticker = read_ticker(folder)
    assert ticker == {
        "heartbeat_at": datetime.fromtimestamp(1766134800.25, TZ).isoformat(),
        "last_success_at": datetime.fromtimestamp(1766134790.5, TZ).isoformat(),
    }
    assert "4242" not in repr(ticker)


def test_integer_epochs_are_read(tmp_path):
    folder = cron_dir(tmp_path)
    write_ticker(folder, b"1766134800 1", b"1766134790")
    assert read_ticker(folder)["heartbeat_at"] == datetime.fromtimestamp(
        1766134800, TZ).isoformat()


def test_missing_files_are_null(tmp_path):
    assert read_ticker(cron_dir(tmp_path)) == {"heartbeat_at": None, "last_success_at": None}


@pytest.mark.parametrize("heartbeat", [
    b"1766134800.25 4242" + b" " * 47,  # 65 bytes
    "1766134800.25 ４２".encode(),  # not ASCII
    b"1766134800.25 4242 9",  # three fields
    b"-1766134800.25 4242",  # negative
    b"33000000000 4242",  # after 2999
    b"1766134800.25",  # no pid
    b"",
    b"1766134800.25 4242\n\n",
])
def test_anything_else_is_null(tmp_path, heartbeat):
    folder = cron_dir(tmp_path)
    write_ticker(folder, heartbeat, b"abc")
    assert read_ticker(folder) == {"heartbeat_at": None, "last_success_at": None}


def test_a_linked_ticker_is_null(tmp_path):
    folder = cron_dir(tmp_path)
    other = cron_dir(tmp_path / "ailleurs")
    write_ticker(other)
    symlink_or_skip(folder / "ticker_heartbeat", other / "ticker_heartbeat", directory=False)
    assert read_ticker(folder)["heartbeat_at"] is None
