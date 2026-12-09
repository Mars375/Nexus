"""The chat worker in the lifespan (plan lot 2 PR 3d-iii, G25; cases D18 and D19): started only
when the channel is on, never ticking by itself in the tests, stopped before the engine is
disposed, and a restart sends nothing."""

import pytest
from chats_support import chat_settings, forbid_processes, new_thread, seed_out
from conftest import ActorClient, tailscale_json
from sqlalchemy import text
from sqlalchemy.engine import Engine

from nexus.app import create_app
from nexus.chats import gateway_cli
from nexus.chats import loop as chat_loop
from nexus.chats.settings import ChatSettings
from nexus.config import Settings


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


@pytest.fixture
def attaches(monkeypatch) -> list:
    """Every `attach` the code tries is counted and refused (no process, no network)."""
    seen: list = []

    def refuse(_settings, *_args, **_kwargs):
        seen.append(1)
        raise gateway_cli.GatewayError("gateway_down")

    monkeypatch.setattr(gateway_cli, "attach", refuse)
    return seen


def started(settings):
    return ActorClient(create_app(settings, nodes_runner=tailscale_json))


def message(client, mid: int) -> tuple:
    with client.app.state.sessionmaker() as session:
        return tuple(session.execute(text(
            "SELECT state, state_code FROM chat_messages WHERE id = :i"), {"i": mid}).one())


# --- the quiet fixture ----------------------------------------------------------------------


def test_the_suite_never_ticks_the_chat_worker_by_itself():
    assert chat_loop.POLL_SECONDS >= 3600


# --- D19: the channel off starts nothing ----------------------------------------------------


@pytest.mark.parametrize("changes", [
    {},
    {"chats": ChatSettings(hermes_gateway=True)},
    {"hermes_bin": "hermes"},
], ids=["default", "switch-alone", "binary-alone"])
def test_a_channel_that_is_off_starts_no_worker(tmp_path, attaches, changes):
    if "hermes_bin" in changes:  # a binary that does not exist: nothing is registered
        changes = {"hermes_bin": str(tmp_path / "pas-de-hermes")}
    settings = Settings(data_dir=tmp_path / "data", **changes)
    with started(settings) as client:
        assert client.app.state.chat_worker is None
    assert attaches == []


# --- the channel on: a worker, tied to the probe, stopped before the engine is disposed ------


def test_a_channel_that_is_on_starts_the_worker_and_stops_it_before_the_engine(
        tmp_path, attaches, monkeypatch):
    events: list[str] = []
    real_stop, real_dispose = chat_loop.ChatWorker.stop, Engine.dispose

    async def stop(self):
        events.append("stop begins")
        await real_stop(self)
        events.append("stop ends")

    def dispose(self, *args, **kwargs):
        events.append("dispose")
        return real_dispose(self, *args, **kwargs)

    monkeypatch.setattr(chat_loop.ChatWorker, "stop", stop)
    monkeypatch.setattr(Engine, "dispose", dispose)
    with started(chat_settings(tmp_path)) as client:
        worker = client.app.state.chat_worker
        assert isinstance(worker, chat_loop.ChatWorker) and worker.running
        assert worker.env.observe == client.app.state.chat_channel.record
        events.clear()  # what the start disposed of is not the shutdown
    assert not worker.running
    assert events == ["stop begins", "stop ends", "dispose", "dispose"]
    assert attaches == []  # the quiet fixture: no tick in a test


# --- D18: a restart sends nothing --------------------------------------------------------------


def test_a_restart_in_flight_sends_nothing(tmp_path, attaches):
    settings = chat_settings(tmp_path)
    with started(settings) as client:
        mid = seed_out(client, new_thread(client), "submitting")
        queued = seed_out(client, new_thread(client), "queued")
    with started(settings) as client:
        assert message(client, mid) == ("unknown", "restart_in_flight")
        assert message(client, queued) == ("failed", "restart_not_sent")
        client.portal.call(client.app.state.chat_worker.tick)  # one pass, by hand
        assert message(client, mid) == ("unknown", "restart_in_flight")
    assert attaches == []
