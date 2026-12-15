"""The routes `stop` and `resolve-lost` (plan lot 2 PR 4c, H12, H13, H14; K12 extended): the order
of the refusals, the idempotent answers, the 200 and 202 answers built from the committed state,
a gesture in flight against an abandon in both directions, and a log with fixed words only.
The application runs with its worker; the scripted Hermes is on its loop."""

import threading

import pytest
from chats_support import detail, new_thread, raw, scalar, seed_out, send
from readback_support import barrier_hook, in_background, live
from test_chats_threads import channel_off
from worker_support import AID, START, Sim, inbound, seed_wait, state

from nexus.chats import api_gestures, turns

WRONG_STATE = {"code": "wrong_state",
               "message": "message : ce geste n'est pas permis dans son état actuel"}
NOT_FOUND = {"code": "not_found", "message": "message introuvable"}
STARTED = {"status": "started", "execution_generation": 7}
LOST = {"status": "unknown", "execution_generation": 3}

# route -> (the message it serves: state, code; the frame with effect it may send)
GESTURES = {
    "stop": ("admitted", None, "session.interrupt"),
    "resolve-lost": ("unknown", "turn_lost", "prompt.resolve_unknown"),
}
EVERY = pytest.mark.parametrize("route", sorted(GESTURES))


def post(client, route, mid, **kwargs):
    return client.post(f"/api/chats/messages/nx-chatmsg-{mid}/{route}", **kwargs)


def seeded(client, sim, route, **kwargs):
    name, code, _frame = GESTURES[route]
    return seed_wait(client, sim, state=name, code=code, at=START, **kwargs)[1]


def abandon(client, mid):
    return client.post(f"/api/chats/messages/nx-chatmsg-{mid}/abandon")


# --- the order of the refusals -----------------------------------------------------------------


@EVERY
@pytest.mark.parametrize("ref", ["nx-chatmsg-0", "nx-chatmsg-999999", "nx-chatmsg-01",
                                 "nx-chat-1", "zq-forgé"])
def test_an_unknown_message_is_a_404_without_echo(tmp_path, monkeypatch, route, ref):
    with live(tmp_path, monkeypatch, Sim()) as (client, rig, _worker):
        res = client.post(f"/api/chats/messages/{ref}/{route}")
        assert res.status_code == 404 and detail(res) == NOT_FOUND and rig.attaches == []


@EVERY
def test_an_agent_is_refused_before_the_lookup(tmp_path, monkeypatch, route):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, route)
        for ref in [f"nx-chatmsg-{mid}", "nx-chatmsg-999999", "zq"]:
            res = client.post(f"/api/chats/messages/{ref}/{route}",
                              headers=client.headers_for("helios"))
            assert res.status_code == 403 and detail(res)["code"] == "human_only"
        assert rig.attaches == [] and state(client, mid) == GESTURES[route][:2]


@pytest.mark.parametrize(("route", "name", "code"), [
    ("stop", "cancelled", "turn_interrupted"), ("resolve-lost", "lost", None),
    ("resolve-lost", "answered", None)])
def test_a_message_already_done_is_a_200_without_a_connection(
        tmp_path, monkeypatch, route, name, code):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seed_wait(client, sim, state=name, code=code, at=START)[1]
        res = post(client, route, mid)
        assert res.status_code == 200 and res.json()["state"] == name and rig.attaches == []


@pytest.mark.parametrize(("route", "name", "code"), [
    ("stop", "queued", None), ("stop", "submitting", None), ("stop", "failed", "gateway_down"),
    ("stop", "answered", None), ("stop", "lost", None), ("stop", "abandoned", None),
    ("stop", "unknown", "turn_lost"), ("stop", "unknown", "foreign_rows"),
    ("stop", "unknown", "submit_lost"), ("stop", "unknown", None),
    ("resolve-lost", "queued", None), ("resolve-lost", "admitted", None),
    ("resolve-lost", "cancelled", "turn_interrupted"),
    ("resolve-lost", "unknown", "reply_timeout"), ("resolve-lost", "unknown", "foreign_rows"),
    ("resolve-lost", "unknown", "restart_in_flight"),
])
def test_any_other_state_or_code_is_a_409_wrong_state_without_a_connection(
        tmp_path, monkeypatch, route, name, code):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seed_wait(client, sim, state=name, code=code, at=START)[1]
        res = post(client, route, mid)
        assert res.status_code == 409 and detail(res) == WRONG_STATE
        assert rig.attaches == [] and state(client, mid) == (name, code)
        place = client.get(f"/api/chats/messages/nx-chatmsg-{mid}").json()
        assert route.replace("-", "_") not in place["actions"]  # never offered where refused


@EVERY
def test_an_incoming_message_is_a_409_wrong_state(tmp_path, monkeypatch, route):
    with live(tmp_path, monkeypatch, Sim()) as (client, rig, _worker):
        incoming = seed_out(client, new_thread(client), "received", direction="in")
        res = post(client, route, incoming)
        assert res.status_code == 409 and detail(res) == WRONG_STATE and rig.attaches == []


@EVERY
def test_the_channel_off_is_a_409_channel_disabled_before_any_connection(
        tmp_path, monkeypatch, route):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, route)
        channel_off(client)
        res = post(client, route, mid, json={"ignored": True})
        assert res.status_code == 409 and detail(res)["code"] == "channel_disabled"
        assert rig.attaches == [] and state(client, mid) == GESTURES[route][:2]


# --- the answers -------------------------------------------------------------------------------


def test_a_stop_of_an_admitted_message_is_a_202_that_names_the_state(
        tmp_path, monkeypatch, caplog):
    sim = Sim()
    sim.receipts = [STARTED]
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, "stop", replies=("réponse secrète",))
        with caplog.at_level("DEBUG"):
            res = post(client, "stop", mid)
        assert res.status_code == 202 and res.json()["state"] == "admitted"
        assert res.json()["id"] == f"nx-chatmsg-{mid}"
        assert client.get(f"/api/chats/messages/nx-chatmsg-{mid}").json()["actions"] == ["stop"]
        assert sim.interrupts[0]["execution_generation"] == 7
        assert "prompt.submit" not in rig.methods() and inbound(client) == 0
    lines = [r.getMessage() for r in caplog.records]
    assert f"chat : message nx-chatmsg-{mid} arrêt demandé par loic (admitted)" in lines
    assert not [line for line in lines if "secrète" in line or AID in line or "execution" in line]


def test_a_stop_that_writes_the_end_is_a_200_cancelled(tmp_path, monkeypatch, caplog):
    sim = Sim()
    sim.receipts = [STARTED]
    sim.after_interrupt = [{"status": "terminal", "outcome": "interrupted"}]
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seed_wait(client, sim, state="unknown", code="reply_timeout", at=START)[1]
        with caplog.at_level("DEBUG"):
            res = post(client, "stop", mid)
        assert res.status_code == 200 and res.json()["state"] == "cancelled"
        assert res.json()["state_code"] == "turn_interrupted"
    assert f"chat : message nx-chatmsg-{mid} arrêt demandé par loic (cancelled)" in [
        r.getMessage() for r in caplog.records]


def test_a_turn_not_started_is_a_409_and_the_message_is_unchanged(tmp_path, monkeypatch):
    sim = Sim()
    sim.receipts = [{"status": "queued", "execution_generation": 7}]
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim, "stop")
        res = post(client, "stop", mid)
        assert res.status_code == 409 and detail(res)["code"] == "turn_not_started"
        assert sim.interrupts == [] and state(client, mid) == ("admitted", None)


def test_a_lost_turn_is_closed_and_the_thread_is_free(tmp_path, monkeypatch, caplog):
    sim = Sim()
    sim.receipts = [LOST]
    sim.resolution = {"status": "terminal", "outcome": "cancelled"}
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        chat, mid = seed_wait(client, sim, state="unknown", code="turn_lost", at=START)
        assert send(client, chat).status_code == 409  # held by the lost turn
        with caplog.at_level("DEBUG"):
            res = post(client, "resolve-lost", mid)
        assert res.status_code == 200 and res.json()["state"] == "lost"
        assert client.get(f"/api/chats/messages/nx-chatmsg-{mid}").json()["actions"] == []
        assert sim.resolves[0]["execution_generation"] == 3
        assert "prompt.submit" not in rig.methods()
        assert send(client, chat).status_code == 202  # free again
    lines = [r.getMessage() for r in caplog.records]
    assert f"chat : message nx-chatmsg-{mid} tour perdu clos par loic (lost)" in lines
    assert not [line for line in lines if AID in line]


def test_a_lost_turn_with_its_reply_is_answered(tmp_path, monkeypatch):
    sim = Sim()
    sim.receipts = [LOST]
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim, "resolve-lost", replies=("réponse produite",))
        res = post(client, "resolve-lost", mid)
        assert res.status_code == 200 and res.json()["state"] == "answered"
        assert inbound(client) == 1


def test_a_resolution_still_running_is_a_202_and_the_state_is_kept(tmp_path, monkeypatch):
    sim = Sim()
    sim.receipts = [LOST]
    sim.resolution = {"status": "started"}
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim, "resolve-lost")
        res = post(client, "resolve-lost", mid)
        assert res.status_code == 202 and res.json()["state"] == "unknown"
        assert res.json()["state_code"] == "turn_lost"
        assert client.get(f"/api/chats/messages/nx-chatmsg-{mid}").json()["actions"] == [
            "resolve_lost", "abandon"]
        assert state(client, mid) == ("unknown", "turn_lost")


def test_a_turn_still_run_by_hermes_is_a_409_turn_not_lost(tmp_path, monkeypatch):
    sim = Sim()
    sim.receipts = [STARTED]
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seeded(client, sim, "resolve-lost")
        res = post(client, "resolve-lost", mid)
        assert res.status_code == 409 and detail(res)["code"] == "turn_not_lost"
        assert sim.resolves == []


@EVERY
def test_a_gateway_that_is_down_is_a_503_and_nothing_is_written(tmp_path, monkeypatch, route):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seeded(client, sim, route)
        rig.attach_errors = [api_gestures.gesture_runner.GatewayError("gateway_down")]
        res = post(client, route, mid)
        assert res.status_code == 503 and detail(res)["code"] == "gateway_down"
        assert state(client, mid) == GESTURES[route][:2]


@EVERY
def test_an_answer_never_fails_after_a_commit(tmp_path, monkeypatch, route):
    from sqlalchemy.exc import OperationalError

    sim = Sim()
    sim.receipts = [LOST] if route == "resolve-lost" else [
        {"status": "terminal", "outcome": "interrupted"}]
    calls, original = [], api_gestures.api.message_out

    def message_out(message, measured_at):
        calls.append(1)
        if len(calls) > 1:  # the first is the snapshot taken before the gesture
            raise OperationalError("SELECT", {}, Exception("locked"))
        return original(message, measured_at)

    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seed_wait(client, sim, state="unknown", code=GESTURES[route][1] or "reply_timeout",
                        at=START)[1]
        monkeypatch.setattr(api_gestures.api, "message_out", message_out)
        res = post(client, route, mid)
        assert res.status_code == 200 and res.json()["id"] == f"nx-chatmsg-{mid}"
        assert res.json()["state"] in ("answered", "cancelled")
        assert state(client, mid)[0] == res.json()["state"]


def test_a_message_deleted_right_after_the_commit_gives_the_committed_state(
        tmp_path, monkeypatch):
    sim = Sim()
    sim.receipts = [LOST]
    real = turns.settle
    holder = []

    def settle_then_delete(session, message_id, *args, **kwargs):
        done = real(session, message_id, *args, **kwargs)
        raw(holder[0], "DELETE FROM chat_threads WHERE id = 1")  # cascades to the message
        return done

    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        holder.append(client)
        mid = seeded(client, sim, "resolve-lost")
        monkeypatch.setattr(turns, "settle", settle_then_delete)
        res = post(client, "resolve-lost", mid)
        assert res.status_code == 200 and res.json()["state"] == "answered"
        assert scalar(client, "SELECT count(*) FROM chat_messages") == 0


# --- K12 extended: the guard of the gestures is shared with Abandonner ---------------------------


@EVERY
def test_an_abandon_during_a_gesture_is_a_409_gesture_pending(tmp_path, monkeypatch, route):
    sim = Sim()
    sim.receipts = [LOST] if route == "resolve-lost" else [STARTED]
    hook, entered, release = barrier_hook()
    sim.hooks["runtime.describe"] = hook  # between the read of the state and the frames
    with live(tmp_path, monkeypatch, sim) as (client, _rig, _worker):
        mid = seed_wait(client, sim, state="unknown", code="turn_lost" if route != "stop"
                        else "reply_timeout", at=START)[1]
        working = in_background(lambda: post(client, route, mid))
        try:
            assert entered.wait(10)
            res = abandon(client, mid)
            assert res.status_code == 409 and detail(res)["code"] == "gesture_pending"
            assert state(client, mid)[0] == "unknown"  # nothing written by the abandon
        finally:
            release()  # also when the hook was never reached: a failure, not a hang
        assert working.join().status_code in (200, 202)  # the gesture ends, its frame is sent
        assert len(sim.interrupts) + len(sim.resolves) == 1
        assert abandon(client, mid).status_code in (200, 409)


@EVERY
def test_a_gesture_during_an_abandon_is_a_409_and_sends_no_frame(tmp_path, monkeypatch, route):
    sim = Sim()
    sim.receipts = [LOST] if route == "resolve-lost" else [STARTED]
    inside, go = threading.Event(), threading.Event()
    real = turns.abandon

    def held(session, message_id):
        inside.set()
        assert go.wait(10)
        return real(session, message_id)

    monkeypatch.setattr(turns, "abandon", held)
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        mid = seed_wait(client, sim, state="unknown", code="turn_lost" if route != "stop"
                        else "reply_timeout", at=START)[1]
        abandoning = in_background(lambda: abandon(client, mid))
        try:
            assert inside.wait(10)
            res = post(client, route, mid)
            assert res.status_code == 409 and detail(res)["code"] == "gesture_pending"
            assert rig.attaches == [] and rig.methods() == []
            assert sim.interrupts == [] and sim.resolves == []
        finally:
            go.set()
        assert abandoning.join().status_code == 200 and state(client, mid)[0] == "abandoned"
        assert post(client, route, mid).status_code == 409  # a plain wrong state now
