"""Support for the tests of Relire (plan lot 2 PR 4b-ii): the gesture run by the worker of a
harness (`readback`), and the whole application with its chat worker on a scripted Hermes
(`live`), whose gateway runs on the loop of the application so the routes can be driven."""

from __future__ import annotations

import asyncio
import threading
from contextlib import contextmanager
from datetime import timedelta

from chat_worker_support import Harness, until
from chats_support import chat_settings, forbid_processes
from conftest import ActorClient, tailscale_json
from sender_support import VirtualClock
from worker_support import START, Rig

from nexus.app import create_app
from nexus.chats import gateway_cli, waiter
from nexus.chats.gesture_runner import GestureError
from nexus.chats.settings import ChatSettings

MAX_MINUTES = 1  # the wait of a reply: one minute in these tests


def settings_of(tmp_path):
    return chat_settings(tmp_path, chats=ChatSettings(hermes_gateway=True,
                                                      reply_max_minutes=MAX_MINUTES))


def minutes(count: float) -> timedelta:
    return timedelta(minutes=count)


async def attempt(worker, message_id: int, kind: str = "readback"):
    """The outcome of a gesture, or the `GestureError` it ended with."""
    try:
        return await worker.gesture(message_id, kind)
    except GestureError as error:
        return error


def drive(client, settings, sim, scenario, **options):
    """A worker on the scripted Hermes: the scenario runs, then the connections must close (or
    be a wait's). Returns the harness."""
    async def main():
        async with Harness(client, settings, sim, **options) as harness:
            await scenario(harness)
            assert sim.misaimed == []  # no frame with effect aimed at another session
            await until(lambda: harness.open_connections() == 0 or harness.worker.waiting,
                        "the connections of the gesture are closed")
            return harness
    return asyncio.run(main())


def gesture(client, settings, sim, mid, kind, **options):
    """Run one gesture; returns the harness and the outcome (or its `GestureError`)."""
    box = {}

    async def scenario(h):
        box["out"] = await attempt(h.worker, mid, kind)

    return drive(client, settings, sim, scenario, **options), box["out"]


@contextmanager
def live(tmp_path, monkeypatch, sim, **gateway):
    """The application with its chat worker (channel on), a virtual clock on the worker and
    the scripted Hermes on the loop of the application. Yields `(client, rig, worker)`."""
    forbid_processes(monkeypatch)
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)
    settings = settings_of(tmp_path)
    with ActorClient(create_app(settings, nodes_runner=tailscale_json)) as client:
        rig = Rig(client, settings, sim, **gateway)
        client.portal.call(rig.__aenter__)
        monkeypatch.setattr(gateway_cli, "attach", rig.attach)
        worker = client.app.state.chat_worker
        worker.env.clock = VirtualClock(START)
        try:
            yield client, rig, worker
        finally:
            client.portal.call(worker.stop)
            client.portal.call(rig.__aexit__, None, None, None)


def in_background(call):
    """Run `call()` in a thread; `.join()` gives its result (an exception is re-raised)."""
    box: dict = {}

    def target() -> None:
        try:
            box["result"] = call()
        except BaseException as error:  # noqa: BLE001 - handed to the joiner
            box["error"] = error

    thread = threading.Thread(target=target)
    thread.start()

    class Handle:
        def join(self, timeout: float = 10.0):
            thread.join(timeout)
            assert not thread.is_alive(), "the call did not end"
            if "error" in box:
                raise box["error"]
            return box["result"]

    return Handle()


def barrier_hook():
    """A hook of the scripted Hermes that stops a frame until `release()` is called from the test
    thread; `entered` is set when the frame has arrived."""
    entered, released, state = threading.Event(), threading.Event(), {}

    async def hook(_ws, _frame):
        state["loop"] = asyncio.get_running_loop()
        state["gate"] = asyncio.Event()
        entered.set()
        if released.is_set():  # released before the frame arrived: nothing to wait for
            state["gate"].set()
        await state["gate"].wait()
        return False

    def release() -> None:
        """Safe before, during or after the frame: `released` is set first, the hook reads it
        after publishing its gate, so one of the two sides always opens the gate."""
        released.set()
        loop, gate = state.get("loop"), state.get("gate")
        if loop is not None and gate is not None:
            loop.call_soon_threadsafe(gate.set)

    return hook, entered, release
