"""The `conversations_loop` task (spec §6.1; plan PR 2 §5.8): idle by default, one pass at a
time, a clean stop before the engines are disposed, failures logged by class only."""

import asyncio
import logging
import threading
import time
from dataclasses import replace

import pytest
from claude_sessions_support import NOW, conversation, migrated, user, write_session
from conftest import ActorClient, tailscale_json
from conversations_support import recording, under

from nexus import app as app_module
from nexus.app import create_app
from nexus.conversations import ingest_hermes, loop, store
from nexus.conversations.loop import Conversations


@pytest.fixture
def db(tmp_path):
    database = migrated(tmp_path)
    yield database
    database.engine.dispose()


@pytest.fixture
def root(tmp_path):
    path = tmp_path / ".claude" / "projects"
    path.mkdir(parents=True)
    return path


def test_without_a_root_a_tick_lists_and_opens_nothing(db, root, tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_session(home / ".claude" / "projects", [user("jamais lu")])
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    write_session(root, [user("jamais lu non plus")])

    with recording() as events:
        Conversations(db.factory, db.settings).tick(NOW)

    assert not under(events, home) and not under(events, root.parent)
    assert db.scalar("SELECT count(*) FROM conversation_messages") == 0


def test_with_a_root_a_tick_reads_the_sessions(db, root):
    write_session(root, conversation(3))

    conv = Conversations(db.factory, db.with_settings(conv_claude_root=root))
    conv.tick(NOW)

    assert db.scalar("SELECT count(*) FROM conversation_messages") == 3
    assert conv.state.status["claude-code"].state == "ok"


def test_hermes_is_read_only_when_its_setting_is_set(db, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(ingest_hermes, "hermes_pass",
                        lambda *args, **kwargs: calls.append((args, kwargs)) or
                        ingest_hermes.SourceStatus())
    Conversations(db.factory, db.settings).tick(NOW)
    assert calls == []
    hermes = tmp_path / "hermes" / "state.db"

    conv = Conversations(db.factory, db.with_settings(conv_hermes_db=hermes,
                                                      hermes_profile="mnema"))
    conv.tick(NOW)

    (args, kwargs), = calls
    assert args[1] == hermes
    assert (kwargs["sources"], kwargs["helios_profile"]) == (("cli",), "mnema")
    assert "hermes" in conv.state.status
    assert "hermes" not in conv.disabled
    assert "hermes" in Conversations(db.factory, db.settings).disabled


def test_the_lifespan_creates_the_loop_and_runs_no_pass_at_startup(settings, root):
    app = create_app(replace(settings, conv_claude_root=root), nodes_runner=tailscale_json)
    write_session(root, conversation(2))

    with ActorClient(app):
        conv = app.state.conversations
        assert isinstance(conv, Conversations) and conv.state.status == {}
        assert conv.state.last_purge_at is None
    assert conv.stopping.is_set()


def test_a_failing_tick_is_logged_by_its_class_and_the_loop_goes_on(monkeypatch, caplog):
    ticks = []

    class Failing:
        def tick(self):
            ticks.append(1)
            raise ValueError("C:\\Users\\x\\.claude\\projects\\secret.jsonl")

    sleeps = []

    async def fake_sleep(_seconds):
        sleeps.append(1)
        if len(sleeps) > 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(loop.asyncio, "sleep", fake_sleep)
    with caplog.at_level(logging.DEBUG, logger="nexus.conversations"), pytest.raises(
            asyncio.CancelledError):
        asyncio.run(loop.loop(Failing(), 60))

    assert len(ticks) == 3
    records = [r for r in caplog.records if r.name == "nexus.conversations"]
    assert records and all(r.exc_info is None for r in records)
    assert all("ValueError" in r.getMessage() and ".claude" not in r.getMessage()
               for r in records)


def blocking_batches(monkeypatch, gate: threading.Event, order: list) -> threading.Event:
    """Batches wait for `gate`; the returned event is set once the first batch is entered."""
    real, entered = store.write_batch, threading.Event()

    def blocked(*args, **kwargs):
        order.append("batch")
        entered.set()
        gate.wait(10)
        time.sleep(0.1)
        result = real(*args, **kwargs)
        order.append("batch done")
        return result

    monkeypatch.setattr(store, "write_batch", blocked)
    return entered


def test_stop_raises_the_flag_and_waits_for_the_pass(db, root, monkeypatch):
    for n in range(2):
        write_session(root, conversation(3), session=f"0000000{n}-0000-4000-8000-000000000000")
    conv = Conversations(db.factory, db.with_settings(conv_claude_root=root))
    order: list = []
    entered = blocking_batches(monkeypatch, conv.stopping, order)
    thread = threading.Thread(target=conv.tick, args=(NOW,))
    thread.start()
    try:
        assert entered.wait(5)
        assert conv.stop(5) is True
    finally:
        conv.stopping.set()
        thread.join(5)

    assert order == ["batch", "batch done"]  # the second file was never read
    conv.tick(NOW)  # after stop: nothing
    assert order == ["batch", "batch done"]


def test_stop_gives_up_after_its_timeout(db, root, monkeypatch):
    write_session(root, conversation(3))
    conv = Conversations(db.factory, db.with_settings(conv_claude_root=root))
    release, order = threading.Event(), []
    entered = blocking_batches(monkeypatch, release, order)
    thread = threading.Thread(target=conv.tick, args=(NOW,))
    thread.start()
    try:
        assert entered.wait(5)
        assert conv.stop(0.2) is False
    finally:
        release.set()
        thread.join(5)


def lifespan_pass(app, monkeypatch, gate_of) -> tuple[list, threading.Event, threading.Thread]:
    """A pass started inside the lifespan, its batches held by `gate_of(conv)`; the engine's
    `dispose` is recorded in the same `order`."""
    conv, order = app.state.conversations, []
    entered = blocking_batches(monkeypatch, gate_of(conv), order)
    real_dispose = app.state.engine.dispose
    monkeypatch.setattr(app.state.engine, "dispose",
                        lambda: (order.append("dispose"), real_dispose())[1])
    thread = threading.Thread(target=conv.tick, args=(NOW,))
    thread.start()
    return order, entered, thread


def test_the_lifespan_disposes_the_engine_only_after_the_pass(settings, root, monkeypatch):
    write_session(root, conversation(3))
    app = create_app(replace(settings, conv_claude_root=root), nodes_runner=tailscale_json)
    thread = None
    try:
        with ActorClient(app):
            order, entered, thread = lifespan_pass(app, monkeypatch, lambda c: c.stopping)
            assert entered.wait(5)
    finally:
        app.state.conversations.stopping.set()
        if thread is not None:
            thread.join(5)

    assert order == ["batch", "batch done", "dispose"]


def test_the_lifespan_waits_past_its_stop_timeout_before_disposing(settings, root, monkeypatch,
                                                                    caplog):
    monkeypatch.setattr(app_module, "CONVERSATIONS_STOP_SECONDS", 0.2)
    write_session(root, conversation(3))
    app = create_app(replace(settings, conv_claude_root=root), nodes_runner=tailscale_json)
    release, threads = threading.Event(), []

    def outlast(conv):  # the pass ends 0.6 s after the flag: past the 0.2 s timeout
        def run():
            conv.stopping.wait(10)
            time.sleep(0.6)
            release.set()
        threads.append(threading.Thread(target=run))
        threads[-1].start()
        return release

    try:
        with ActorClient(app):
            order, entered, thread = lifespan_pass(app, monkeypatch, outlast)
            threads.append(thread)
            assert entered.wait(5)
    finally:
        release.set()
        for started in threads:
            started.join(5)

    assert order == ["batch", "batch done", "dispose"]
    assert any("encore en cours" in r.getMessage() for r in caplog.records)


def test_two_ticks_from_two_threads_run_one_after_the_other(db, root, monkeypatch):
    write_session(root, conversation(6))
    conv = Conversations(db.factory, db.with_settings(conv_claude_root=root))
    inside, overlaps = [], []
    real = store.write_batch

    def watched(*args, **kwargs):
        inside.append(1)
        overlaps.append(len(inside))
        time.sleep(0.05)
        try:
            return real(*args, **kwargs)
        finally:
            inside.pop()

    monkeypatch.setattr(store, "write_batch", watched)
    threads = [threading.Thread(target=conv.tick, args=(NOW,)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert max(overlaps) == 1
    assert db.scalar("SELECT count(*) FROM conversation_messages") == 6
    assert db.scalar("SELECT message_count FROM conversations") == 6


def test_an_api_write_goes_through_between_two_batches(settings, root, monkeypatch):
    write_session(root, conversation(1200))
    app = create_app(replace(settings, conv_claude_root=root), nodes_runner=tailscale_json)
    paused, resume, answered = threading.Event(), threading.Event(), []
    real = store.write_batch
    calls = []

    def pausing(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            paused.set()
            resume.wait(10)
        return real(*args, **kwargs)

    with ActorClient(app) as client:
        monkeypatch.setattr(store, "write_batch", pausing)
        thread = threading.Thread(target=app.state.conversations.tick, args=(NOW,))
        thread.start()
        assert paused.wait(10)
        started = time.perf_counter()
        res = client.post("/api/tasks", json={"title": "pendant la passe", "objective": "o"})
        answered.append((res.status_code, time.perf_counter() - started))
        resume.set()
        thread.join(10)

    assert answered[0][0] == 201 and answered[0][1] < 1.0
    status = app.state.conversations.state.status["claude-code"]
    assert status.messages_written == 1200 and status.state == "ok"
