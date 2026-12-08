"""Races on a send (plan lot 2 PR 2, N9; cases 36 to 41). The reads made before the write are
gated so every thread passes them before any of them writes, like `test_runs_races.py`: the
database and the counts made under the write lock are what settle the race."""

import logging
import sqlite3
import threading

import pytest
from chats_support import (
    api_key,
    chat_settings,
    detail,
    forbid_processes,
    new_thread,
    raw,
    scalar,
    seed_out,
    send,
    thread_id,
)
from sqlalchemy.exc import OperationalError

from nexus.chats import store


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def race(calls):
    """Run each call in its own thread, released together; returns the results in order."""
    barrier = threading.Barrier(len(calls))
    out = [None] * len(calls)

    def work(i):
        barrier.wait()
        out[i] = calls[i]()

    threads = [threading.Thread(target=work, args=(i,)) for i in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return out


def gate_reads(monkeypatch, parties: int, then=None):
    """Every send waits at the end of its reads until `parties` sends got there."""
    gate = threading.Barrier(parties)
    real = store.check_turn

    def gated(*args, **kwargs):
        real(*args, **kwargs)
        gate.wait(timeout=10)
        if then is not None:
            then()

    monkeypatch.setattr(store, "check_turn", gated)


def statuses(results) -> list[int]:
    return sorted(r.status_code for r in results)


def outgoing(client) -> int:
    return scalar(client, "SELECT count(*) FROM chat_messages WHERE direction = 'out'")


def test_two_sends_in_one_thread_leave_one_message(client, monkeypatch):
    chat = new_thread(client)
    client.token_for("loic")
    gate_reads(monkeypatch, 2)
    results = race([lambda: send(client, chat, "un"), lambda: send(client, chat, "deux")])
    assert statuses(results) == [202, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert detail(loser)["code"] == "reply_pending"
    assert outgoing(client) == 1


def test_three_clicks_with_one_key_are_one_message(client, monkeypatch):
    chat, key = new_thread(client), api_key()
    client.token_for("loic")
    gate_reads(monkeypatch, 3)
    results = race([lambda: send(client, chat, "pont", key=key) for _ in range(3)])
    assert statuses(results) == [200, 200, 202]
    assert len({r.json()["id"] for r in results}) == 1
    assert outgoing(client) == 1


def test_the_rate_holds_across_two_threads(client, monkeypatch):
    seeded = new_thread(client)
    for _ in range(29):
        seed_out(client, seeded, "answered")
    first, second = new_thread(client), new_thread(client)
    client.token_for("loic")
    gate_reads(monkeypatch, 2)
    results = race([lambda: send(client, first), lambda: send(client, second)])
    assert statuses(results) == [202, 429]
    assert outgoing(client) == 30


def test_the_capacity_holds_across_two_threads(client, monkeypatch):
    for _ in range(3):
        seed_out(client, new_thread(client), "queued")
    first, second = new_thread(client), new_thread(client)
    client.token_for("loic")
    gate_reads(monkeypatch, 2)
    results = race([lambda: send(client, first), lambda: send(client, second)])
    assert statuses(results) == [202, 409]
    assert detail(next(r for r in results if r.status_code == 409))["code"] == "chat_capacity"
    assert outgoing(client) == 4


def test_a_thread_deleted_between_the_reads_and_the_insert_is_a_404(client, monkeypatch,
                                                                    settings):
    chat = new_thread(client)
    gate_reads(monkeypatch, 1, then=lambda: raw(client, "DELETE FROM chat_threads WHERE id = :id",
                                                id=thread_id(chat)))
    res = send(client, chat)
    assert res.status_code == 404 and detail(res)["message"] == "discussion introuvable"
    assert outgoing(client) == 0
    with sqlite3.connect(settings.db_path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_busy_database_is_a_503(client, monkeypatch, caplog):
    chat = new_thread(client)

    def locked(*_args, **_kwargs):
        raise OperationalError("INSERT", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(store, "enqueue", locked)
    with caplog.at_level(logging.WARNING, logger="nexus.chats"):
        res = send(client, chat)
    assert res.status_code == 503 and res.headers["retry-after"] == "1"
    assert detail(res) == {"code": "index_busy",
                           "message": "discussions : base occupée, réessaie dans un instant"}
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
    assert lines == ["chats api : send (db_busy, OperationalError)"]


def test_a_replay_that_wins_between_the_two_reads_is_a_200(client, monkeypatch):
    # B's replay read finds nothing; A's identical send commits right after it, before B's turn
    # checks: B gets A's message back (200), not 409 reply_pending.
    from nexus.chats.models import ChatMessage
    from nexus.clock import now

    chat, key = new_thread(client), api_key()
    client.token_for("loic")
    real = store.replay
    won: list[int] = []

    def a_commits_after_b_reads(session, thread, client_key, masked):
        found = real(session, thread, client_key, masked)
        if found is None and not won:  # B's first read, then A commits the same send
            at = now()
            with client.app.state.sessionmaker.begin() as other:
                message = ChatMessage(thread_id=thread, direction="out", author="loic", at=at,
                                      body=masked, redacted=False, truncated=False,
                                      state="queued", client_key=client_key, created_at=at)
                other.add(message)
                other.flush()
                won.append(message.id)
        return found

    monkeypatch.setattr(store, "replay", a_commits_after_b_reads)
    res = send(client, chat, "pont", key=key)
    assert res.status_code == 200
    assert res.json()["id"] == f"nx-chatmsg-{won[0]}"
    assert outgoing(client) == 1
