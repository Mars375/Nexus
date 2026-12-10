"""The gestures run by the chat worker (plan lot 2 PR 4b, H8; cases W1 to W5): one per message,
four at most, bounded to 45 s for the exchanges only, never an answer of failure after a durable
change or a frame with effect, and ended with the worker. The bodies here are probes: what a
real gesture decides is tested with the gesture itself."""

import asyncio
import logging
import threading

import pytest
from chat_worker_support import Harness, until
from chats_support import chat_settings, forbid_processes, marker
from worker_support import SID, Sim

from nexus.chats import gateway_cli
from nexus.chats import gateway_shapes as shapes
from nexus.chats import gesture_runner as runner
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gesture_runner import GestureError, Outcome
from nexus.chats.link import Stopping

UNKNOWN = Outcome("unknown", "reply_timeout")


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def run(client, settings, sim, scenario, **options):
    async def main():
        async with Harness(client, settings, sim, **options) as harness:
            await scenario(harness)
            return harness
    return asyncio.run(main())


def probe(monkeypatch, body, kind="probe") -> None:
    monkeypatch.setitem(runner.BODIES, kind, body)


async def settled(harness) -> None:
    await until(lambda: harness.open_connections() == 0, "the sockets are closed")


def refusal(error: GestureError) -> tuple[int, str]:
    return error.status, error.code


async def failure(awaitable) -> GestureError:
    with pytest.raises(GestureError) as caught:
        await awaitable
    return caught.value


# --- W1: one gesture a message, four in all ---------------------------------------------------


def test_one_gesture_per_message(client, settings, monkeypatch):
    gate, opened = asyncio.Event(), []

    async def body(gesture):
        await gesture.open(SID)
        opened.append(gesture.message_id)
        await gate.wait()
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        first = asyncio.create_task(h.worker.gesture(7, "probe"))
        await until(lambda: opened == [7], "the first gesture is on")
        attaches = len(h.rig.attaches)
        error = await failure(h.worker.gesture(7, "probe"))
        assert refusal(error) == (409, "gesture_pending")
        assert len(h.rig.attaches) == attaches  # no connection for the loser
        gate.set()
        assert await first == UNKNOWN
        assert await h.worker.gesture(7, "probe") == UNKNOWN  # free again once it ended
        await settled(h)

    run(client, settings, Sim(), scenario)


def test_four_gestures_to_hermes_at_most(client, settings, monkeypatch):
    gate, opened = asyncio.Event(), []

    async def body(gesture):
        await gesture.open(SID)
        opened.append(gesture.message_id)
        await gate.wait()
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        tasks = [asyncio.create_task(h.worker.gesture(n, "probe")) for n in range(1, 5)]
        await until(lambda: len(opened) == 4, "four gestures are on")
        attaches = len(h.rig.attaches)
        error = await failure(h.worker.gesture(5, "probe"))
        assert refusal(error) == (409, "gesture_pending")
        assert len(h.rig.attaches) == attaches
        with h.worker.hold(9, remote=False) as taken:  # an abandon opens no connection
            assert taken is True
        gate.set()
        await asyncio.gather(*tasks)
        assert await h.worker.gesture(5, "probe") == UNKNOWN
        await settled(h)

    run(client, settings, Sim(), scenario)


def test_hold_is_taken_without_waiting_and_shared_with_the_gestures(
        client, settings, monkeypatch):
    async def body(_gesture):
        raise AssertionError("never runs: the guard is held")

    probe(monkeypatch, body)

    async def scenario(h):
        with h.worker.hold(3, remote=False) as first:
            assert first is True
            with h.worker.hold(3, remote=False) as second:
                assert second is False
            with h.worker.hold(3) as third:
                assert third is False
            error = await failure(h.worker.gesture(3, "probe"))
            assert refusal(error) == (409, "gesture_pending")
            with h.worker.hold(4, remote=False) as other:
                assert other is True
        with h.worker.hold(3) as again:
            assert again is True

    run(client, settings, Sim(), scenario)


def test_hold_works_from_a_thread(client, settings):
    async def scenario(h):
        seen = []

        def from_thread():
            with h.worker.hold(5, remote=False) as taken:
                seen.append(taken)
                with h.worker.hold(5, remote=False) as again:
                    seen.append(again)

        await asyncio.to_thread(from_thread)
        assert seen == [True, False]
        with h.worker.hold(5) as free:
            assert free is True  # the thread gave it back

    run(client, settings, Sim(), scenario)


def test_the_guard_is_given_back_when_the_gesture_fails(client, settings, monkeypatch):
    async def body(_gesture):
        raise RuntimeError("bug")

    probe(monkeypatch, body)

    async def scenario(h):
        with pytest.raises(RuntimeError):
            await h.worker.gesture(2, "probe")
        with h.worker.hold(2) as taken:
            assert taken is True

    run(client, settings, Sim(), scenario)


def test_an_unknown_kind_is_a_programming_error(client, settings):
    async def scenario(h):
        with pytest.raises(KeyError):
            await h.worker.gesture(2, "nothing")
        with h.worker.hold(2) as taken:  # nothing was taken
            assert taken is True

    run(client, settings, Sim(), scenario)


# --- W2: the bound of the exchanges -----------------------------------------------------------


def test_a_silent_gateway_gives_503_gateway_timeout_and_the_socket_is_closed(
        client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.2)
    sim, stuck = Sim(), asyncio.Event()

    async def silent(_ws, _frame):
        await stuck.wait()
        return True

    sim.hooks["session.resume"] = silent

    async def body(gesture):
        await gesture.open(SID)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        try:
            error = await failure(h.worker.gesture(1, "probe"))
            assert refusal(error) == (503, "gateway_timeout")
            await settled(h)
        finally:
            stuck.set()

    run(client, settings, sim, scenario)


def test_the_bound_is_shared_by_every_exchange_of_a_gesture(client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.3)

    async def body(gesture):
        for _ in range(3):  # each exchange is short, together they pass the bound
            async with gesture.exchange():
                await asyncio.sleep(0.15)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "gateway_timeout")

    run(client, settings, Sim(), scenario)


# --- W3: what the bound does not cut ----------------------------------------------------------


def test_a_write_outlives_the_bound_and_its_state_is_the_answer(client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.1)
    inside, release = threading.Event(), threading.Event()
    written = []

    def work(_session):
        inside.set()
        release.wait(5)
        written.append(1)
        return "settled"

    async def body(gesture):
        await gesture.open(SID)
        await asyncio.sleep(0.2)  # outside any exchange: the bound is not on
        got = await gesture.write(work, lambda _result: Outcome("answered", None, wrote=True))
        assert got == "settled"
        return Outcome("answered", None, wrote=True)

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.to_thread(inside.wait, 5)
        await asyncio.sleep(0.3)  # the bound is long past while the write is held
        assert not task.done()
        release.set()
        assert (await task).state == "answered" and written == [1]

    run(client, settings, Sim(), scenario)


def test_the_bound_after_a_frame_with_effect_is_a_202_with_the_known_state(
        client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.2)

    async def body(gesture):
        await gesture.open(SID)
        gesture.effect(UNKNOWN)
        async with gesture.exchange():
            await asyncio.sleep(5)
        raise AssertionError("not reached")

    probe(monkeypatch, body)

    async def scenario(h):
        found = await h.worker.gesture(1, "probe")
        assert found == Outcome("unknown", "reply_timeout", status=202)
        await settled(h)

    run(client, settings, Sim(), scenario)


def test_a_cut_after_a_frame_with_effect_is_a_202_a_cut_before_is_a_503(
        client, settings, monkeypatch):
    async def cut(_gesture_unused=None):
        raise GatewayError("gateway_down")

    async def after(gesture):
        gesture.effect(UNKNOWN)
        async with gesture.exchange():
            await cut()

    async def before(gesture):
        async with gesture.exchange():
            await cut()

    async def scenario(h):
        probe(monkeypatch, after)
        assert (await h.worker.gesture(1, "probe")).status == 202
        probe(monkeypatch, before)
        error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "gateway_down")

    run(client, settings, Sim(), scenario)


def test_a_refusal_is_a_503_even_after_a_frame_with_effect(client, settings, monkeypatch):
    # A refused frame did nothing: "not done" is true, and nothing is written.
    sim = Sim()
    sim.refuse["prompt.receipt"] = "not_found"

    async def body(gesture):
        await gesture.open(SID)
        gesture.effect(UNKNOWN)
        async with gesture.exchange():
            live = gesture.link.opened.live_id
            await shapes.receipt(gesture.link.conn, live, "adm-1")

    probe(monkeypatch, body)

    async def scenario(h):
        error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "gateway_refused")

    run(client, settings, sim, scenario)


# --- W4: the stop of the worker ---------------------------------------------------------------


def test_stop_during_the_attach_is_a_503_chat_stopping_and_the_attach_is_awaited(
        client, settings, monkeypatch):
    inside, release, finished = threading.Event(), threading.Event(), []

    def hold_the_attach():
        inside.set()
        release.wait(5)
        finished.append(1)

    async def body(gesture):
        await gesture.open(SID)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        h.rig.attach_errors = [hold_the_attach]
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.to_thread(inside.wait, 5)
        stopping = asyncio.create_task(h.worker.stop())
        await asyncio.sleep(0.1)
        assert not stopping.done()  # `stop` waits for the thread of `attach`
        release.set()
        await stopping
        assert finished == [1]
        error = await failure(task)
        assert refusal(error) == (503, "chat_stopping")
        await settled(h)

    run(client, settings, Sim(), scenario)


def test_stop_during_a_write_gives_the_state_it_validated(client, settings, monkeypatch):
    inside, release = threading.Event(), threading.Event()

    def work(_session):
        inside.set()
        release.wait(5)
        return "settled"

    async def body(gesture):
        await gesture.open(SID)
        await gesture.write(work, lambda _result: Outcome("cancelled", "turn_interrupted",
                                                          wrote=True))
        raise AssertionError("cancelled before the end")

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.to_thread(inside.wait, 5)
        stopping = asyncio.create_task(h.worker.stop())
        await asyncio.sleep(0.1)
        assert not task.done() and not stopping.done()  # the write is not interrupted
        release.set()
        found = await task
        assert found == Outcome("cancelled", "turn_interrupted", wrote=True)
        await stopping
        await settled(h)

    run(client, settings, Sim(), scenario)


def test_stop_before_any_write_or_effect_is_a_503_chat_stopping(client, settings, monkeypatch):
    gate = asyncio.Event()

    async def body(gesture):
        await gesture.open(SID)
        await gate.wait()
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await until(lambda: h.open_connections() == 1, "the gesture is attached")
        await h.worker.stop()
        error = await failure(task)
        assert refusal(error) == (503, "chat_stopping")
        await settled(h)
        assert "session.detach" not in h.methods()  # cancelled: the socket only is closed
        with h.worker.hold(1) as taken:  # the guard is given back
            assert taken is True

    run(client, settings, Sim(), scenario)


def test_stop_after_a_frame_with_effect_is_a_202(client, settings, monkeypatch):
    gate, marked = asyncio.Event(), asyncio.Event()

    async def body(gesture):
        await gesture.open(SID)
        gesture.effect(UNKNOWN)
        marked.set()  # the gateway counts the connection at its open, before the effect
        await gate.wait()
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.wait_for(marked.wait(), 5)
        await h.worker.stop()
        assert await task == Outcome("unknown", "reply_timeout", status=202)

    run(client, settings, Sim(), scenario)


def test_a_gesture_after_stop_is_refused(client, settings, monkeypatch):
    async def body(_gesture):
        raise AssertionError("never runs")

    probe(monkeypatch, body)

    async def scenario(h):
        await h.worker.stop()
        error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "chat_stopping")
        assert h.rig.attaches == []

    run(client, settings, Sim(), scenario)


def test_the_answer_is_computed_before_the_cleanup(client, settings, monkeypatch):
    # A detach that fails after the commit changes nothing to what the gesture answers.
    sim = Sim()
    sim.refuse["session.detach"] = "gone"

    async def body(gesture):
        await gesture.open(SID)
        await gesture.write(lambda _s: 1, lambda _r: Outcome("answered", None, wrote=True))
        return Outcome("answered", None, wrote=True)

    probe(monkeypatch, body)

    async def scenario(h):
        assert (await h.worker.gesture(1, "probe")).state == "answered"
        await settled(h)
        assert "session.detach" in h.methods()

    run(client, settings, sim, scenario)


def test_a_write_error_before_any_commit_is_left_to_the_route(client, settings, monkeypatch):
    def work(_session):
        raise Stopping  # what `Db` raises when the worker is stopping, under its lock

    async def body(gesture):
        await gesture.write(work, lambda _r: Outcome("answered", None))

    probe(monkeypatch, body)

    async def scenario(h):
        error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "chat_stopping")

    run(client, settings, Sim(), scenario)


# --- W5: the failures of the opening ----------------------------------------------------------

OPEN_CODES = ["gateway_timeout", "gateway_incompatible", "gateway_profile", "gateway_outdated",
              "hermes_bin_missing", "gateway_down", "gateway_not_local"]


@pytest.mark.parametrize("code", OPEN_CODES)
def test_an_attach_failure_is_a_503_with_its_fixed_code(client, settings, monkeypatch, caplog,
                                                        code):
    async def body(gesture):
        await gesture.open(SID)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        h.rig.attach_errors = [GatewayError(code)]
        with caplog.at_level(logging.DEBUG):
            error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, code)
        assert code not in error.message and error.message

    run(client, settings, Sim(), scenario)


def test_a_session_resume_refused_is_gateway_session_id_without_the_reason(
        client, settings, monkeypatch, caplog):
    mark = marker()
    sim = Sim()
    sim.refuse["session.resume"] = mark

    async def body(gesture):
        await gesture.open(SID)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        with caplog.at_level(logging.DEBUG):
            error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "gateway_session_id")
        assert mark not in repr(vars(error)) and mark not in caplog.text
        await settled(h)

    run(client, settings, sim, scenario)


def test_a_receipt_refused_is_gateway_refused_without_the_reason(
        client, settings, monkeypatch, caplog):
    mark = marker()
    sim = Sim()
    sim.refuse["prompt.receipt"] = mark

    async def body(gesture):
        await gesture.open(SID)
        async with gesture.exchange():
            await shapes.receipt(gesture.link.conn, gesture.link.opened.live_id, "adm-1")

    probe(monkeypatch, body)

    async def scenario(h):
        with caplog.at_level(logging.DEBUG, logger=""), caplog.at_level(
                logging.DEBUG, logger="websockets"):
            error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "gateway_refused")
        assert mark not in repr((error.code, error.message, error.args)) + caplog.text
        assert error.__context__ is None and error.__cause__ is None
        await settled(h)

    run(client, settings, sim, scenario)


def test_every_code_of_the_gateway_has_its_fixed_words():
    assert set(runner.WORDS) == gateway_cli.BEFORE_FRAME | {"gateway_refused"}
    assert all(runner.WORDS.values())
