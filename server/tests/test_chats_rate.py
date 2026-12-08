"""At most 30 sends an hour for the whole of Nexus (plan lot 2 PR 2, N10; cases 33 to 35). The
clock of `chats.store` is replaced; seeds go through the ORM (instants stored in UTC)."""

from datetime import UTC, datetime, timedelta

import pytest
from chats_support import (
    api_key,
    chat_settings,
    detail,
    forbid_processes,
    new_thread,
    scalar,
    secret,
    seed_out,
    send,
)

from nexus.chats import store
from nexus.clock import TZ

NOW = datetime.fromisoformat("2026-12-08T10:00:00+01:00")
SETTLED = [("answered", None), ("failed", None), ("failed", "restart_not_sent")]


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def frozen(monkeypatch, at: datetime = NOW):
    monkeypatch.setattr(store, "now", lambda: at)


def seed_sends(client, ages: list[float], *, direction: str = "out", at: datetime = NOW) -> str:
    """Settled messages created `age` seconds before `at`, in one thread of their own."""
    chat = new_thread(client)
    for i, age in enumerate(ages):
        state, code = SETTLED[i % len(SETTLED)]
        stamp = (at.astimezone(UTC) - timedelta(seconds=age)).astimezone(TZ)  # elapsed time
        seed_out(client, chat, state if direction == "out" else "received", code=code,
                 at=stamp, created_at=stamp, direction=direction)
    return chat


def outgoing(client) -> int:
    return scalar(client, "SELECT count(*) FROM chat_messages WHERE direction = 'out'")


def test_the_thirtieth_send_passes_and_the_thirty_first_is_refused(client, monkeypatch):
    seed_sends(client, [60.0 * i for i in range(29)])
    frozen(monkeypatch)
    chat = new_thread(client)
    assert send(client, chat, "trentième").status_code == 202
    other = new_thread(client)
    res = send(client, other, "trente et unième")
    assert res.status_code == 429 and detail(res)["code"] == "chat_rate_limited"
    assert outgoing(client) == 30


def test_the_window_is_strict(client, monkeypatch):
    seed_sends(client, [10.0] * 29 + [3600.0])
    frozen(monkeypatch)
    assert send(client, new_thread(client)).status_code == 202  # 3600 s ago no longer counts
    seed_sends(client, [3599.0])
    assert send(client, new_thread(client)).status_code == 429  # 3599 s ago still does


def test_incoming_messages_do_not_count(client, monkeypatch):
    seed_sends(client, [10.0] * 40, direction="in")
    frozen(monkeypatch)
    assert send(client, new_thread(client)).status_code == 202


def test_a_replay_and_a_refusal_write_nothing(client, monkeypatch):
    seed_sends(client, [10.0] * 28)
    frozen(monkeypatch)
    chat, key = new_thread(client), api_key()
    assert send(client, chat, "pont", key=key).status_code == 202
    assert send(client, chat, "pont", key=key).status_code == 200
    assert send(client, chat, "autre").status_code == 409  # reply_pending
    assert send(client, new_thread(client), f"clé {secret()}").status_code == 409  # confirm
    assert outgoing(client) == 29
    assert send(client, new_thread(client)).status_code == 202


@pytest.mark.parametrize(("oldest", "expected"), [(3599.5, 1), (1800.25, 1800), (3000.0, 600)])
def test_retry_after_is_when_the_oldest_send_leaves_the_window(client, monkeypatch, oldest,
                                                                expected):
    seed_sends(client, [oldest] + [1.0] * 29)
    frozen(monkeypatch)
    res = send(client, new_thread(client))
    assert res.status_code == 429
    assert res.headers["retry-after"] == str(expected)
    assert detail(res) == {"code": "chat_rate_limited",
                           "message": "discussions : 30 envois par heure au plus ; "
                                      "réessaie plus tard"}


def paris(*args: int, fold: int = 0) -> datetime:
    """A wall-clock time in the zone of `nexus.clock.now`, as the route really receives it."""
    return datetime(*args, tzinfo=TZ, fold=fold)


@pytest.mark.parametrize("now", [
    paris(2026, 10, 25, 2, 10, fold=1),  # autumn: 01:10Z, the second 02:10
    paris(2026, 3, 29, 3, 15),  # spring: 01:15Z, 02:15 does not exist
], ids=["fall-back", "spring-forward"])
def test_instants_are_compared_as_instants_across_the_dst_change(client, monkeypatch, now):
    # 29 sends 50 minutes before and 5 sends 65 minutes before, in elapsed time.
    seed_sends(client, [50 * 60.0] * 29 + [65 * 60.0] * 5, at=now)
    frozen(monkeypatch, now)
    assert send(client, new_thread(client)).status_code == 202
    assert send(client, new_thread(client)).status_code == 429


def test_retry_after_counts_elapsed_time_across_the_dst_change(client, monkeypatch):
    # The oldest send is 02:40+02:00 (00:40Z), 30 minutes before 02:10+01:00 (01:10Z) in
    # elapsed time: 1800 s in UTC, 5400 s in wall-clock time.
    now = paris(2026, 10, 25, 2, 10, fold=1)
    seed_sends(client, [30 * 60.0] * 30, at=now)
    frozen(monkeypatch, now)
    res = send(client, new_thread(client))
    assert res.status_code == 429
    assert res.headers["retry-after"] == "1800"


def test_an_instant_without_microseconds_is_compared_by_instant(client, monkeypatch):
    # The bound itself (no microsecond) is out; one microsecond after it is in.
    seed_sends(client, [3600.0] * 5 + [3600.0 - 1e-6] * 29)
    frozen(monkeypatch)
    assert NOW.microsecond == 0
    assert send(client, new_thread(client)).status_code == 202
    assert send(client, new_thread(client)).status_code == 429
