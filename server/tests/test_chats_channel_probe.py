"""The channel state checked by `attach` (plan lot 2 PR 3a, G12; cases A15 to A21).

`GET /api/chat-channels` runs at most one `attach` a minute, one at a time, in the request's
thread; never a WebSocket. The answer names neither URL, port, ticket, profile nor binary.
"""

import threading
from datetime import UTC, datetime, timedelta

import pytest
from chats_support import chat_settings, forbid_processes
from conftest import ActorClient, tailscale_json
from gateway_support import (
    HOME,
    answer,
    calls,
    make_fake_gateway,
    payload,
    ready,
    release,
    set_answers,
    ticket,
)
from process_support import wait_until

from nexus import actors
from nexus.adapters import hermes
from nexus.app import create_app
from nexus.chats import channel
from nexus.chats.settings import ChatSettings

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_kanban_adapter(monkeypatch):
    """The fake is a real file: without this, `create_app` would probe it as the Hermes kanban
    adapter. Only the chat's `attach` may reach it here."""
    monkeypatch.setattr(hermes, "register_configured", lambda *_args: False)


@pytest.fixture
def fake(tmp_path):
    return make_fake_gateway(tmp_path / "fake")


@pytest.fixture
def clock(monkeypatch):
    """The probe's clock, moved by the test."""
    state = {"at": T0}
    monkeypatch.setattr(channel, "now", lambda: state["at"])
    return state


def app_client(settings):
    return ActorClient(create_app(settings, nodes_runner=tailscale_json))


def gateway_settings(tmp_path, fake, **changes):
    return chat_settings(tmp_path, hermes_bin=str(fake), **changes)


def read_channel(client) -> tuple[dict, str]:
    res = client.get("/api/chat-channels")
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    [found] = res.json()["channels"]
    return found, res.text


def test_channel_off_probes_nothing(tmp_path, fake, monkeypatch):
    forbid_processes(monkeypatch)
    settings = gateway_settings(tmp_path, fake, chats=ChatSettings())
    with app_client(settings) as client:
        found, _ = read_channel(client)
    assert (found["enabled"], found["state"], found["code"]) == (False, "disabled", "channel_off")
    assert calls(fake) == []


def test_switch_without_binary_is_unavailable(tmp_path, monkeypatch):
    forbid_processes(monkeypatch)
    with app_client(chat_settings(tmp_path)) as client:  # a binary that does not exist
        found, _ = read_channel(client)
    assert (found["enabled"], found["state"], found["code"]) == (
        True, "unavailable", "hermes_bin_missing")
    assert found["source"] == "hermes-gateway" and found["last_check_at"] is not None
    with app_client(chat_settings(tmp_path, hermes_bin=None)) as client:
        found, _ = read_channel(client)
    assert (found["enabled"], found["state"], found["code"]) == (
        False, "disabled", "hermes_bin_missing")
    assert found["source"] == "nexus.settings" and found["last_check_at"] is None


def test_channel_ok_says_nothing_of_the_gateway(tmp_path, fake, clock):
    value = ticket()
    set_answers(fake.parent, ready(value))
    with app_client(gateway_settings(tmp_path, fake)) as client:
        found, text = read_channel(client)
    assert (found["enabled"], found["state"], found["code"]) == (True, "ok", None)
    assert found["source"] == "hermes-gateway"
    assert datetime.fromisoformat(found["last_check_at"]) == T0
    flat = text.replace("\\\\", "\\")
    for leak in ("ws://", "47011", value, value[2:], HOME, "fake-gateway-cli", str(fake.parent)):
        assert leak not in flat, leak
    assert len(calls(fake)) == 1


def test_channel_probe_at_most_once_a_minute(tmp_path, fake, clock):
    set_answers(fake.parent, ready(ticket()))
    with app_client(gateway_settings(tmp_path, fake)) as client:
        read_channel(client)
        clock["at"] = T0 + timedelta(seconds=59)
        found, _ = read_channel(client)
        assert len(calls(fake)) == 1
        assert datetime.fromisoformat(found["last_check_at"]) == T0
        clock["at"] = T0 + timedelta(seconds=60)
        found, _ = read_channel(client)
    assert len(calls(fake)) == 2
    assert datetime.fromisoformat(found["last_check_at"]) == T0 + timedelta(seconds=60)


def test_concurrent_probes_spawn_one_attach(tmp_path, fake, clock):
    set_answers(fake.parent, answer(payload(ticket()), hold=True))
    out = {}
    with app_client(gateway_settings(tmp_path, fake)) as client:
        client.token_for("loic")  # issued before the threads race
        first = threading.Thread(target=lambda: out.setdefault("first", read_channel(client)))
        first.start()
        wait_until(lambda: len(calls(fake)) == 1, "the first attach is running")
        second, _ = read_channel(client)  # while the first attach is held
        release(fake)
        first.join(timeout=30)
        assert not first.is_alive()
        held, _ = out["first"]
        third, _ = read_channel(client)
    assert (second["state"], second["code"], second["source"]) == (
        "pending", None, "nexus.settings")
    assert held["state"] == "ok" and third["state"] == "ok"
    assert len(calls(fake)) == 1


def test_a_running_probe_serves_the_previous_state(tmp_path, fake, clock):
    set_answers(fake.parent, answer(exit=7), answer(payload(ticket()), hold=True))
    out = {}
    with app_client(gateway_settings(tmp_path, fake)) as client:
        client.token_for("loic")
        assert read_channel(client)[0]["code"] == "gateway_inaccessible"
        clock["at"] = T0 + timedelta(seconds=60)
        probe = threading.Thread(target=lambda: out.setdefault("probe", read_channel(client)))
        probe.start()
        wait_until(lambda: len(calls(fake)) == 2, "the second attach is running")
        during, _ = read_channel(client)
        release(fake)
        probe.join(timeout=30)
    assert (during["state"], during["code"]) == ("unavailable", "gateway_inaccessible")
    assert datetime.fromisoformat(during["last_check_at"]) == T0
    assert out["probe"][0]["state"] == "ok"


@pytest.mark.parametrize(("scenario", "expected"), [
    (answer(exit=3), ("incompatible", "gateway_incompatible")),
    (ready("tk" + "b" * 32, client_code_sha="autre5ha"), ("outdated", "gateway_outdated")),
    (answer(exit=4), ("unavailable", "gateway_profile")),
    (answer(exit=5), ("unavailable", "gateway_timeout")),
    (answer(exit=6), ("unavailable", "gateway_draining")),
    (answer(exit=7), ("unavailable", "gateway_inaccessible")),
    (answer(exit=1), ("unavailable", "gateway_down")),
    (ready("tk" + "b" * 32, endpoint={"profile_id": "work"}), ("unavailable", "gateway_profile")),
    (ready("tk" + "b" * 32, url="ws://192.168.1.2:47011/api/ws"),
     ("unavailable", "gateway_not_local")),
], ids=["3", "sha", "4", "5", "6", "7", "other", "profile", "url"])
def test_probe_states(tmp_path, fake, clock, scenario, expected):
    set_answers(fake.parent, scenario)
    with app_client(gateway_settings(tmp_path, fake)) as client:
        found, text = read_channel(client)
    assert (found["state"], found["code"]) == expected
    assert found["enabled"] is True and found["source"] == "hermes-gateway"
    assert "ws://" not in text and "47011" not in text


def test_agents_never_trigger_a_probe(tmp_path, fake, monkeypatch):
    forbid_processes(monkeypatch)
    with app_client(gateway_settings(tmp_path, fake)) as client:
        for agent in sorted(actors.AGENTS):
            res = client.get("/api/chat-channels", headers={"X-Nexus-Actor": agent})
            assert res.status_code == 403, agent
    assert calls(fake) == []
