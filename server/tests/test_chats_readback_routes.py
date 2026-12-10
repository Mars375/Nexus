"""The route of Relire and the guard of Abandonner (plan lot 2 PR 4b-ii, H7, H14; cases K7 to
K12): the order of the refusals, the idempotent answers, a gesture in flight against an abandon
in both directions, a row already stored, and an answer that never fails after a commit. The
application runs with its worker; the scripted Hermes is on its loop."""

import threading

import pytest
from chats_support import detail, new_thread, raw, scalar, seed_out
from readback_support import barrier_hook, in_background, live
from test_chats_threads import channel_off
from worker_support import START, Sim, inbound, seed_wait, state

from nexus.chats import api_gestures, turns
from nexus.chats import gesture_runner as runner

WRONG_STATE = {"code": "wrong_state",
               "message": "message : ce geste n'est pas permis dans son état actuel"}
NOT_FOUND = {"code": "not_found", "message": "message introuvable"}


def readback(client, mid, **kwargs):
    return client.post(f"/api/chats/messages/nx-chatmsg-{mid}/readback", **kwargs)


def abandon(client, mid):
    return client.post(f"/api/chats/messages/nx-chatmsg-{mid}/abandon")


def seeded(client, sim, code="reply_timeout", name="unknown", **kwargs):
    return seed_wait(client, sim, state=name, code=code, at=START, **kwargs)[1]


# --- the order of the refusals ----------------------------------------------------------------


@pytest.mark.parametrize("ref", ["nx-chatmsg-0", "nx-chatmsg-999999", "nx-chatmsg-01",
                                 "nx-chat-1", "zq-forgé"])
def test_an_unknown_message_is_a_404_without_echo(tmp_path, monkeypatch, ref):
    with live(tmp_path, monkeypatch, Sim()) as (client, rig, _worker):
        res = client.post(f"/api/chats/messages/{ref}/readback")
        assert res.status_code == 404 and detail(res) == NOT_FOUND and rig.attaches == []


def test_an_agent_is_refused_before_the_lookup(tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim)
        for ref in [f"nx-chatmsg-{mid}", "nx-chatmsg-999999", "zq"]:
            res = client.post(f"/api/chats/messages/{ref}/readback",
                              headers=client.headers_for("helios"))
            assert res.status_code == 403 and detail(res)["code"] == "human_only"
        assert rig.attaches == [] and state(client, mid) == ("unknown", "reply_timeout")


@pytest.mark.parametrize("name", ["admitted", "answered", "cancelled", "failed_after_submit"])
def test_a_message_already_read_is_a_200_without_a_connection(tmp_path, monkeypatch, name):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, None, name)
        res = readback(client, mid)
        assert res.status_code == 200 and res.json()["state"] == name
        assert res.json()["id"] == f"nx-chatmsg-{mid}" and rig.attaches == []


@pytest.mark.parametrize(("name", "code"), [
    ("queued", None), ("submitting", None), ("failed", "gateway_down"), ("lost", None),
    ("abandoned", None), ("unknown", "submit_lost"), ("unknown", "gateway_refused"),
    ("unknown", "restart_in_flight"), ("unknown", "turn_lost"),
])
def test_any_other_state_or_code_is_a_409_wrong_state_without_a_connection(
        tmp_path, monkeypatch, name, code):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, code, name)
        res = readback(client, mid)
        assert res.status_code == 409 and detail(res) == WRONG_STATE
        assert rig.attaches == [] and state(client, mid) == (name, code)
        place = client.get(f"/api/chats/messages/nx-chatmsg-{mid}").json()
        assert "readback" not in place["actions"]  # never offered where it is refused


def test_an_incoming_message_is_a_409_wrong_state(tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        chat = new_thread(client)
        incoming = seed_out(client, chat, "received", direction="in")
        res = readback(client, incoming)
        assert res.status_code == 409 and detail(res) == WRONG_STATE and rig.attaches == []


def test_the_channel_off_is_a_409_channel_disabled_before_any_connection(
        tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim)
        channel_off(client)
        res = readback(client, mid)
        assert res.status_code == 409 and detail(res)["code"] == "channel_disabled"
        assert rig.attaches == [] and state(client, mid) == ("unknown", "reply_timeout")


# --- the answers ---------------------------------------------------------------------------------


def test_a_settled_turn_is_a_200_with_the_message_and_a_log_line(tmp_path, monkeypatch, caplog):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, replies=("réponse secrète",))
        with caplog.at_level("DEBUG"):
            res = readback(client, mid)
        assert res.status_code == 200
        assert res.json()["state"] == "answered" and res.json()["state_code"] is None
        assert inbound(client) == 1 and "prompt.submit" not in rig.methods()
    lines = [r.getMessage() for r in caplog.records]
    assert f"chat : message nx-chatmsg-{mid} relu par loic (answered)" in lines
    assert not [line for line in lines if "secrète" in line or "adm-1" in line]


def test_an_ambiguous_turn_is_a_200_unknown_foreign_rows(tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim, replies=())
        res = readback(client, mid)
        assert res.status_code == 200 and res.json()["state_code"] == "foreign_rows"
        assert res.json()["state"] == "unknown"


def test_a_gateway_that_is_down_is_a_503_and_nothing_is_written(tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim)
        rig.attach_errors = [runner.GatewayError("gateway_down")]
        res = readback(client, mid)
        assert res.status_code == 503 and detail(res)["code"] == "gateway_down"
        assert state(client, mid) == ("unknown", "reply_timeout")
        assert readback(client, mid).status_code == 200  # the next click works


# --- K8, K12: a gesture and an abandon exclude each other ---------------------------------------


def test_an_abandon_during_a_readback_is_a_409_gesture_pending(tmp_path, monkeypatch):
    sim = Sim()
    hook, entered, release = barrier_hook()
    sim.hooks["runtime.describe"] = hook
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim)
        reading = in_background(lambda: readback(client, mid))
        assert entered.wait(10)
        res = abandon(client, mid)
        assert res.status_code == 409 and detail(res)["code"] == "gesture_pending"
        assert state(client, mid) == ("unknown", "reply_timeout")  # nothing written
        release()
        done = reading.join()
        assert done.status_code == 200 and done.json()["state"] == "answered"
        assert abandon(client, mid).status_code == 409  # settled meanwhile: a plain wrong state


def test_a_readback_during_an_abandon_is_a_409_and_sends_no_frame(tmp_path, monkeypatch):
    sim = Sim()
    inside, go = threading.Event(), threading.Event()
    real = turns.abandon

    def held(session, message_id):
        inside.set()
        assert go.wait(10)
        return real(session, message_id)

    monkeypatch.setattr(turns, "abandon", held)
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim)
        abandoning = in_background(lambda: abandon(client, mid))
        assert inside.wait(10)
        res = readback(client, mid)
        assert res.status_code == 409 and detail(res)["code"] == "gesture_pending"
        assert rig.attaches == [] and rig.methods() == []
        go.set()
        assert abandoning.join().status_code == 200
        assert state(client, mid)[0] == "abandoned"


def test_the_guard_is_given_back_after_an_abandon_and_a_readback(tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, _rig, worker):
        mid = seeded(client, sim)
        assert readback(client, mid).status_code == 200
        other = seeded(client, sim, sid="20261208_101500_d4e5f6")
        assert abandon(client, other).status_code == 200
        with worker.hold(mid) as taken, worker.hold(other) as taken_other:
            assert taken and taken_other


def test_an_abandon_without_a_worker_needs_no_guard(tmp_path, monkeypatch):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim)
        monkeypatch.setattr(client.app.state, "chat_worker", None)  # the channel off
        assert abandon(client, mid).status_code == 200
        assert state(client, mid)[0] == "abandoned"


# --- K9: a row of the turn already stored -------------------------------------------------------


@pytest.mark.parametrize("code", ["reply_timeout", "foreign_rows"])
def test_a_row_already_stored_recodes_foreign_rows_and_is_a_200(tmp_path, monkeypatch, code):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        chat, mid = seed_wait(client, sim, state="unknown", code=code, at=START)
        before = scalar(client, "SELECT count(*) FROM chat_messages")
        seed_out(client, chat, "received", direction="in", hermes_row_id=2)  # the reply's row
        res = readback(client, mid)
        assert res.status_code == 200 and res.json()["state_code"] == "foreign_rows"
        assert state(client, mid) == ("unknown", "foreign_rows")
        assert scalar(client, "SELECT count(*) FROM chat_messages") == before + 1  # only the seed


# --- an answer never fails after a commit --------------------------------------------------------


def broken_reads(monkeypatch, error):
    """The read of the answer fails once the gesture has committed (the first `message_out` is
    the snapshot taken before it)."""
    calls = []
    original = api_gestures.api.message_out

    def message_out(message, measured_at):
        calls.append(1)
        if len(calls) > 1:
            raise error
        return original(message, measured_at)

    monkeypatch.setattr(api_gestures.api, "message_out", message_out)


def test_a_database_error_reading_the_answer_gives_the_committed_state(tmp_path, monkeypatch):
    from sqlalchemy.exc import OperationalError

    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim)
        broken_reads(monkeypatch, OperationalError("SELECT", {}, Exception("locked")))
        res = readback(client, mid)
        assert res.status_code == 200
        assert (res.json()["state"], res.json()["id"]) == ("answered", f"nx-chatmsg-{mid}")
        assert state(client, mid) == ("answered", None)


def test_a_message_deleted_right_after_the_commit_gives_the_committed_state(
        tmp_path, monkeypatch):
    sim = Sim()
    real = turns.settle

    def settle_then_delete(session, message_id, *args, **kwargs):
        done = real(session, message_id, *args, **kwargs)
        raw(client_of[0], "DELETE FROM chat_threads WHERE id = 1")  # cascades to the message
        return done

    client_of = []
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        client_of.append(client)
        mid = seeded(client, sim)
        monkeypatch.setattr(turns, "settle", settle_then_delete)
        res = readback(client, mid)
        assert res.status_code == 200 and res.json()["state"] == "answered"
        assert scalar(client, "SELECT count(*) FROM chat_messages") == 0


# --- a stop after the commit of the resumed wait -------------------------------------------------


def test_a_started_turn_resumes_the_wait_and_answers_200_admitted(tmp_path, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    with live(tmp_path, monkeypatch, sim) as (client, rig, worker):
        mid = seeded(client, sim)
        res = readback(client, mid)
        assert res.status_code == 200 and res.json()["state"] == "admitted"
        assert worker.waiting == {mid} and len(rig.attaches) == 1
        assert "prompt.submit" not in rig.methods()
