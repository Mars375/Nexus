"""Retry a failed outgoing message (plan lot 2 PR 4a, H2, H3, H10; cases R1 to R8, R13).

`failed → queued` on Nexus's side only (no frame ever left a `failed` message, so the same
`submission_id` goes again): the latest outgoing message of its thread only, counted in the 30
sends an hour with the retry ledger, refused on capacity and on a pending message.
"""

import logging
import threading
import time
from datetime import UTC, datetime, timedelta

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
)
from test_chats_threads import channel_off

from nexus.chats import retry_ledger, store, transitions, turns
from nexus.chats.models import ChatMessage
from nexus.clock import TZ

NOW = datetime.fromisoformat("2026-12-08T10:00:00+01:00")
CODES = sorted(transitions.BEFORE_FRAME) + ["chat_capacity", "restart_not_sent"]
WRONG_STATE = {"code": "wrong_state",
               "message": "message : ce geste n'est pas permis dans son état actuel"}
SUPERSEDED = {"code": "retry_superseded",
              "message": "message : un message plus récent a déjà été envoyé ; "
                         "écris-le de nouveau"}


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)  # a retry only writes: nothing reaches Hermes


def frozen(monkeypatch, at: datetime = NOW):
    monkeypatch.setattr(store, "now", lambda: at)
    monkeypatch.setattr(turns, "now", lambda: at)


def retry(client, message_id, **kwargs):
    return client.post(f"/api/chats/messages/nx-chatmsg-{message_id}/retry", **kwargs)


def row(client, message_id) -> ChatMessage:
    with client.app.state.sessionmaker() as session:
        found = session.get(ChatMessage, message_id)
        session.expunge(found)
        return found


def aged(seconds: float, at: datetime = NOW) -> datetime:
    return (at.astimezone(UTC) - timedelta(seconds=seconds)).astimezone(TZ)  # elapsed time


def failed_at(client, chat, code="gateway_down", **extra) -> int:
    two_hours = aged(7200)
    return seed_out(client, chat, "failed", code=code, at=two_hours, created_at=two_hours,
                    settled_at=two_hours, **extra)


def refail(client, message_id, code="gateway_outdated") -> None:
    raw(client, "UPDATE chat_messages SET state = 'failed', state_code = :c, "
        "settled_at = created_at, submitted_at = NULL WHERE id = :id", c=code, id=message_id)


def seed_sends(client, count: int, at: datetime = NOW) -> None:
    chat = new_thread(client)
    for i in range(count):
        stamp = aged(60.0 * i, at)
        seed_out(client, chat, "answered", at=stamp, created_at=stamp)


def state_of(client, message_id) -> tuple:
    found = row(client, message_id)
    return found.state, found.state_code


@pytest.mark.parametrize("code", CODES)
def test_retry_requeues_the_same_message(client, monkeypatch, caplog, code):
    chat = new_thread(client)
    failed = failed_at(client, chat, code)
    before = row(client, failed)
    frozen(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        res = retry(client, failed)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    body = res.json()
    assert (body["id"], body["state"], body["state_code"]) == (
        f"nx-chatmsg-{failed}", "queued", None)
    after = row(client, failed)
    assert (after.id, after.client_key, after.body, after.created_at, after.at) == (
        before.id, before.client_key, before.body, before.created_at, before.at)
    assert (after.state_code, after.settled_at, after.admission_id) == (None, None, None)
    assert after.submitted_at == NOW  # the anchor of the new bound
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("nexus.chats")]
    assert lines == [f"chat : message nx-chatmsg-{failed} réessayé par loic"]
    assert client.get(f"/api/chats/{chat}").json()["current_outgoing"]["state"] == "queued"


def test_retry_states_and_refusals(client, monkeypatch):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    assert retry(client, failed).status_code == 200
    again = retry(client, failed)  # a second click: the same answer
    assert again.status_code == 200 and again.json()["state"] == "queued"
    for state in ("submitting", "admitted", "unknown", "answered", "cancelled", "lost",
                  "abandoned", "failed_after_submit"):
        message = seed_out(client, new_thread(client), state)
        res = retry(client, message)
        assert (res.status_code, detail(res)) == (409, WRONG_STATE), state
        assert row(client, message).state == state
    incoming = seed_out(client, new_thread(client), "received", direction="in")
    assert (retry(client, incoming).status_code, detail(retry(client, incoming))) == (
        409, WRONG_STATE)
    for ref in ("nx-chatmsg-0", "nx-chatmsg-99999", "nx-chatmsg-01", "zz"):
        res = client.post(f"/api/chats/messages/{ref}/retry")
        assert (res.status_code, detail(res)["code"]) == (404, "not_found"), ref
    gone = new_thread(client)
    lost = failed_at(client, gone)
    assert client.request("DELETE", f"/api/chats/{gone}", json={"confirm": True}).status_code == 204
    assert retry(client, lost).status_code == 404


def test_an_agent_is_refused_before_anything_else(client):
    failed = failed_at(client, new_thread(client))
    res = client.post("/api/chats/messages/nx-chatmsg-99999/retry",
                      headers=client.headers_for("codex"))
    assert (res.status_code, detail(res)["code"]) == (403, "human_only")
    res = client.post(f"/api/chats/messages/nx-chatmsg-{failed}/retry",
                      headers=client.headers_for("codex"))
    assert (res.status_code, detail(res)["code"]) == (403, "human_only")
    assert row(client, failed).state == "failed"


def test_the_channel_and_the_profile_are_read_at_each_request(client, settings, monkeypatch):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    raw(client, "UPDATE chat_threads SET hermes_session_id = 's', hermes_profile = 'autre' "
        "WHERE id = :id", id=int(chat.removeprefix("nx-chat-")))
    res = retry(client, failed)
    assert (res.status_code, detail(res)["code"]) == (409, "profile_changed")
    assert row(client, failed).state == "failed"
    channel_off(client)
    res = retry(client, failed)
    assert (res.status_code, detail(res)["code"]) == (409, "channel_disabled")
    assert row(client, failed).state == "failed"


def test_retry_only_the_latest_outgoing(client):
    chat = new_thread(client)
    old = failed_at(client, chat)
    newer = seed_out(client, chat, "answered")
    place = client.get(f"/api/chats/messages/nx-chatmsg-{old}").json()
    assert place["actions"] == []  # a retry is not offered on an old message
    res = retry(client, old)
    assert (res.status_code, detail(res)) == (409, SUPERSEDED)
    assert state_of(client, old) == ("failed", "gateway_down")
    assert row(client, newer).state == "answered"
    last = new_thread(client)
    only = failed_at(client, last)
    assert client.get(f"/api/chats/messages/nx-chatmsg-{only}").json()["actions"] == ["retry"]
    assert client.get(f"/api/chats/{last}").json()["pending_actions"] == ["retry"]


def test_retry_respects_capacity(client):
    other = new_thread(client)
    older = failed_at(client, other)
    for _ in range(4):
        seed_out(client, new_thread(client), "queued")
    res = retry(client, older)
    assert (res.status_code, detail(res)["code"]) == (409, "chat_capacity")
    assert state_of(client, older) == ("failed", "gateway_down")  # written then counted: undone
    assert row(client, older).submitted_at is None


@pytest.mark.parametrize(("holder", "code"), [("unknown", "turn_unsettled"),
                                              ("admitted", "reply_pending"),
                                              ("queued", "reply_pending")])
def test_a_pending_message_of_the_thread_refuses_the_retry(client, holder, code):
    # The unique index: only a state no route produces (an older message still pending behind a
    # later failed one) reaches it, so the older one is seeded; the refusal is the holder's.
    chat = new_thread(client)
    seed_out(client, chat, holder)
    failed = failed_at(client, chat)
    res = retry(client, failed)
    assert (res.status_code, detail(res)["code"]) == (409, code)
    assert state_of(client, failed) == ("failed", "gateway_down")  # rolled back
    assert row(client, failed).submitted_at is None


def test_a_failed_message_with_an_admission_is_never_retried(client):
    # No frame ever left a `failed` message (H2): one that holds an admission is a bug elsewhere
    # and must not be sent again.
    failed = failed_at(client, new_thread(client), admission_id="adm-1")
    res = retry(client, failed)
    assert (res.status_code, detail(res)) == (409, WRONG_STATE)
    assert state_of(client, failed) == ("failed", "gateway_down")


def test_retry_races_a_send_for_the_one_pending_slot(client):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    client.token_for("loic")
    barrier = threading.Barrier(2)
    out = {}

    def go(name, call):
        barrier.wait()
        out[name] = call()

    threads = [threading.Thread(target=go, args=("retry", lambda: retry(client, failed))),
               threading.Thread(target=go, args=("send", lambda: send(client, chat, "autre")))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    pending = scalar(client, "SELECT count(*) FROM chat_messages WHERE state IN "
                     "('queued', 'submitting', 'admitted', 'unknown')")
    assert pending == 1
    codes = sorted(r.status_code for r in out.values())
    assert codes in ([200, 409], [202, 409])  # the retry of an older message loses once sent


def test_two_clicks_requeue_once(client):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    client.token_for("loic")
    barrier = threading.Barrier(2)
    out = []

    def go():
        barrier.wait()
        out.append(retry(client, failed))

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(r.status_code for r in out) == [200, 200]  # the same answer twice
    assert state_of(client, failed) == ("queued", None)
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 1


# --- The rate: a retry counts in the 30 sends an hour (H2) --------------------------------


def test_retry_counts_in_the_rate_limit(client, monkeypatch):
    seed_sends(client, 28)
    chat = new_thread(client)
    failed = seed_out(client, chat, "failed", code="gateway_outdated", at=aged(30),
                      created_at=aged(30), settled_at=aged(30))  # the 29th line
    frozen(monkeypatch)
    assert retry(client, failed).status_code == 200  # 29 lines + 0 retries
    refail(client, failed)  # it failed again before the frame, on a permanent code
    res = retry(client, failed)  # 29 lines + 1 retry = 30: the 31st is refused
    assert (res.status_code, detail(res)["code"]) == (429, "chat_rate_limited")
    assert int(res.headers["retry-after"]) >= 1
    assert state_of(client, failed) == ("failed", "gateway_outdated")
    assert row(client, failed).submitted_at is None  # nothing written
    other = send(client, new_thread(client), "nouveau")
    assert (other.status_code, detail(other)["code"]) == (429, "chat_rate_limited")
    frozen(monkeypatch, NOW + timedelta(hours=1, seconds=1))
    assert retry(client, failed).status_code == 200  # the window moved on


def test_a_loop_of_retries_stops_at_the_limit(client, monkeypatch):
    frozen(monkeypatch)
    chat = new_thread(client)
    failed = seed_out(client, chat, "failed", code="gateway_outdated", at=aged(30),
                      created_at=aged(30), settled_at=aged(30))
    accepted = 0
    for _ in range(40):
        res = retry(client, failed)
        if res.status_code == 200:
            accepted += 1
            refail(client, failed)
        else:
            assert res.status_code == 429
            break
    assert accepted == 29  # 1 line + 29 retries = 30; the next would be the 31st
    assert len(client.app.state.chat_retries.since(NOW - timedelta(hours=1))) == 29


def test_retry_after_starts_at_the_oldest_of_lines_and_retries(client, monkeypatch):
    chat = new_thread(client)
    old = aged(1800)
    failed = seed_out(client, chat, "failed", code="gateway_down", at=old, created_at=old,
                      settled_at=old)
    seed_sends(client, 28)  # the oldest line is the one of `failed`... or newer: 1800 s
    frozen(monkeypatch)
    assert retry(client, failed).status_code == 200
    refail(client, failed)
    res = retry(client, failed)
    assert res.status_code == 429
    assert res.headers["retry-after"] == "1800"  # 3600 - 1800: the `failed` line leaves first


def test_a_retry_and_a_send_never_both_pass_the_29th_place(client, monkeypatch):
    # 29 lines; the retry commits and is slow to write its instant in the ledger: a send that
    # counts meanwhile would pass. The ledger lock makes it wait: exactly one passes.
    seed_sends(client, 28)
    failed = seed_out(client, new_thread(client), "failed", code="gateway_outdated",
                      at=aged(30), created_at=aged(30), settled_at=aged(30))
    other = new_thread(client)
    frozen(monkeypatch)
    client.token_for("loic")
    committed = threading.Event()
    real = retry_ledger.RetryLedger.record

    def slow_record(self, at):
        committed.set()  # the retry is committed here
        time.sleep(0.4)
        real(self, at)

    monkeypatch.setattr(retry_ledger.RetryLedger, "record", slow_record)
    out = {}

    def do_retry():
        out["retry"] = retry(client, failed)

    def do_send():
        assert committed.wait(10)
        out["send"] = send(client, other, "pont", key=api_key())

    threads = [threading.Thread(target=do_retry), threading.Thread(target=do_send)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert out["retry"].status_code == 200
    assert out["send"].status_code == 429, out["send"].text


# --- R13: the anchor does not outlive `queued` without a take -----------------------------


def test_the_anchor_is_cleared_when_a_retried_message_fails_again(client, monkeypatch):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    frozen(monkeypatch)
    assert retry(client, failed).status_code == 200
    assert row(client, failed).submitted_at == NOW
    with client.app.state.sessionmaker() as session:
        assert turns.fail_queued(session, failed, "gateway_down")
    after = row(client, failed)
    assert (after.state, after.state_code, after.submitted_at) == (
        "failed", "gateway_down", None)


def test_a_restart_clears_the_anchor(client, settings, monkeypatch):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    frozen(monkeypatch)
    assert retry(client, failed).status_code == 200
    assert store.mark_restart(client.app.state.sessionmaker) == 1
    after = row(client, failed)
    assert (after.state, after.state_code, after.submitted_at) == (
        "failed", "restart_not_sent", None)


def test_a_take_that_came_back_late_keeps_its_submitted_at(client, monkeypatch):
    chat = new_thread(client)
    failed = failed_at(client, chat)
    frozen(monkeypatch)
    assert retry(client, failed).status_code == 200
    later = NOW + timedelta(seconds=61)
    monkeypatch.setattr(turns, "now", lambda: later)
    with client.app.state.sessionmaker() as session:
        taken = turns.take(session, failed, cursor=None, session_id="s", profile="default")
    assert taken.state == "submitting"
    with client.app.state.sessionmaker() as session:
        assert turns.after_frame(session, failed, "failed", "gateway_timeout")
    assert row(client, failed).submitted_at == later  # it did reach `submitting`


def test_a_thread_deleted_after_the_retry_committed_still_answers_queued(client, monkeypatch):
    # A queued message may be deleted with its thread right after the commit: the answer says
    # what was validated (200 `queued`), never a 500 after a durable change.
    chat = new_thread(client)
    failed = failed_at(client, chat)
    real = retry_ledger.RetryLedger.record

    def record_then_delete(self, at):
        real(self, at)
        raw(client, "DELETE FROM chat_threads WHERE id = :id",
            id=int(chat.removeprefix("nx-chat-")))

    monkeypatch.setattr(retry_ledger.RetryLedger, "record", record_then_delete)
    res = retry(client, failed)
    assert res.status_code == 200, res.text
    assert (res.json()["id"], res.json()["state"], res.json()["state_code"]) == (
        f"nx-chatmsg-{failed}", "queued", None)
    assert scalar(client, "SELECT count(*) FROM chat_messages") == 0
