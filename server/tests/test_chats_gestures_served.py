"""The gestures served and the gestures accepted agree (plan lot 2 PR 4c, cases A1 to A4): a
gesture the place of a message serves is never refused as `wrong_state` by its route, every
write a gesture asks for is in the table of transitions, the routes that write are for humans
only, and no gesture ever sends a `prompt.submit` or a method off the allow-list."""

import pytest
from chats_support import detail, new_thread, seed_out
from readback_support import live
from worker_support import START, Sim, seed_wait

from nexus.chats import states, transitions
from nexus.chats.gateway_client import ALLOWED

ROUTES = {"retry": "retry", "readback": "readback", "stop": "stop",
          "resolve_lost": "resolve-lost", "abandon": "abandon"}
WHERE = [("failed", "gateway_down"), ("failed", None), ("admitted", None),
         ("unknown", "reply_timeout"), ("unknown", "foreign_rows"), ("unknown", "turn_lost"),
         ("unknown", "submit_lost"), ("unknown", "gateway_refused"),
         ("unknown", "restart_in_flight"), ("answered", None), ("cancelled", "turn_interrupted"),
         ("failed_after_submit", "turn_failed"), ("lost", None), ("abandoned", None)]


# --- A1 and A3: what is served is accepted, nothing ever submits ---------------------------------


@pytest.mark.parametrize("action", sorted(ROUTES))
def test_a_served_gesture_is_never_a_wrong_state(tmp_path, monkeypatch, action):
    sim = Sim()
    with live(tmp_path, monkeypatch, sim) as (client, rig, _worker):
        for index, (name, code) in enumerate(WHERE):
            if name == "failed":  # a failed message never held an admission
                chat = new_thread(client)
                mid = seed_out(client, chat, name, code=code)
            else:
                chat, mid = seed_wait(client, sim, state=name, code=code, at=START,
                                      sid=f"20261208_101500_{index:06x}")
            place = client.get(f"/api/chats/messages/nx-chatmsg-{mid}").json()
            assert place["actions"] == states.served(name, code)  # the table, nothing else
            if (name, code) == ("unknown", "turn_lost"):  # the thread says the same, in order
                thread = client.get(f"/api/chats/{chat}").json()
                assert thread["pending_actions"] == ["resolve_lost", "abandon"]
            res = client.post(f"/api/chats/messages/nx-chatmsg-{mid}/{ROUTES[action]}")
            refused = res.status_code == 409 and detail(res)["code"] == "wrong_state"
            if action in place["actions"]:
                assert not refused, (name, code)
            else:  # not served: refused, or the idempotent answer of a message already there
                assert refused or res.status_code == 200, (name, code, res.status_code)
        methods = rig.methods()
        assert "prompt.submit" not in methods and set(methods) <= ALLOWED


# --- A2: the routes that write are for humans only -----------------------------------------------


def test_every_writing_route_of_the_chats_is_for_humans_only(tmp_path, monkeypatch):
    with live(tmp_path, monkeypatch, Sim()) as (client, _rig, _worker):
        seen = []
        for route in client.app.openapi()["paths"].items():
            path, methods = route
            if not path.startswith("/api/chats"):
                continue
            for method in set(methods) - {"get", "head", "options"}:
                seen.append((method, path))
                res = client.request(method.upper(), _fill(path),
                                     headers=client.headers_for("helios"), json={})
                assert res.status_code == 403 and detail(res)["code"] == "human_only", (
                    method, path, res.status_code)
        paths = {path for _method, path in seen}
        for route in ROUTES.values():
            assert f"/api/chats/messages/{{chat_msg_ref}}/{route}" in paths


def _fill(path: str) -> str:
    return "/".join("x" if part.startswith("{") else part for part in path.split("/"))


# --- A4: every write a gesture asks for is in the table -----------------------------------------

RECEIPT_OUTCOMES = ["completed", "failed", "cancelled", "interrupted", "surprise", None]


@pytest.mark.parametrize("current", ["reply_timeout", "foreign_rows"])
@pytest.mark.parametrize("outcome", RECEIPT_OUTCOMES)
def test_readback_and_stop_write_what_the_table_allows(current, outcome):
    """Relire and Arrêter (`unknown` `reply_timeout`): the final write of a terminal receipt."""
    state, code = transitions.outcome(outcome)
    transitions.check("unknown", state, code, current=current)


@pytest.mark.parametrize("current", ["reply_timeout", "foreign_rows"])
def test_readback_and_stop_recodes_and_resumes_are_in_the_table(current):
    transitions.check("unknown", "unknown", "turn_lost", current=current)
    transitions.check("unknown", "unknown", "foreign_rows", current=current)
    transitions.check("unknown", "admitted", None, current=current)


def test_clore_writes_only_answered_or_lost_and_nothing_else_is_allowed_from_turn_lost():
    transitions.check("unknown", "answered", None, current="turn_lost")
    transitions.check("unknown", "lost", None, current="turn_lost")
    for outcome in RECEIPT_OUTCOMES[1:]:
        state, code = transitions.outcome(outcome)
        with pytest.raises(ValueError):
            transitions.check("unknown", state, code, current="turn_lost")
    for code in ("turn_lost", "foreign_rows"):
        with pytest.raises(ValueError):
            transitions.check("unknown", "unknown", code, current="turn_lost")
    with pytest.raises(ValueError):
        transitions.check("unknown", "admitted", None, current="turn_lost")
    for current in ("reply_timeout", "foreign_rows", "submit_lost", None):
        with pytest.raises(ValueError):
            transitions.check("unknown", "lost", None, current=current)
