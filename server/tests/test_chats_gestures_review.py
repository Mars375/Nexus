"""The gestures of the chat worker, second round (plan lot 2 PR 4b, review of #245): the stop
before the first step, a refusal after a confirmed frame with effect, a commit never masked by a
later failure, the cleanup past the bound and a stop cancelled twice."""

import asyncio
import logging
import threading

import pytest
from chat_worker_support import until
from chats_support import chat_settings, forbid_processes, marker
from test_chats_gestures import failure, probe, refusal, run, settled
from websockets.protocol import State
from worker_support import SID, Sim

from nexus.chats import gateway_shapes as shapes
from nexus.chats import gesture_runner as runner
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gesture_runner import GestureError, Outcome

UNKNOWN = Outcome("unknown", "reply_timeout")
DONE = Outcome("cancelled", "turn_interrupted", wrote=True)


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def test_a_stop_scheduled_with_the_gesture_is_a_503_chat_stopping(client, settings,
                                                                  monkeypatch):
    async def body(_gesture):
        raise AssertionError("cancelled before its first step")

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        stopping = asyncio.create_task(h.worker.stop())  # same loop turn: the gesture's task
        error = await failure(task)  # has not taken its first step when `stop` cancels it
        assert refusal(error) == (503, "chat_stopping")
        await stopping
        with h.worker.hold(1) as taken:
            assert taken is True

    run(client, settings, Sim(), scenario)


def test_a_refusal_after_the_frame_with_effect_succeeded_is_a_202(client, settings,
                                                                   monkeypatch):
    sim = Sim()
    sim.refuse["prompt.receipt"] = "not_found"

    async def body(gesture):
        await gesture.open(SID)
        gesture.effect(UNKNOWN)
        gesture.confirm()  # the effect frame itself came back
        async with gesture.exchange():
            live = gesture.link.opened.live_id
            await shapes.receipt(gesture.link.conn, live, "adm-1")

    probe(monkeypatch, body)

    async def scenario(h):
        found = await h.worker.gesture(1, "probe")
        assert found == Outcome("unknown", "reply_timeout", status=202)

    run(client, settings, sim, scenario)


def test_a_detached_gesture_logs_an_unexpected_error_by_class_only(
        client, settings, monkeypatch, caplog):
    mark = marker()
    gate = asyncio.Event()

    async def body(_gesture):
        await gate.wait()
        raise RuntimeError(mark)

    probe(monkeypatch, body)

    async def scenario(h):
        with caplog.at_level(logging.DEBUG):
            waiting = asyncio.create_task(h.worker.gesture(1, "probe"))
            await asyncio.sleep(0.05)
            waiting.cancel()  # the request is gone: the gesture goes on alone
            gate.set()
            await until(lambda: not h.worker._gestures, "the gesture ended")
        lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
        assert lines == ["chat : geste échoué (RuntimeError)"]
        assert mark not in caplog.text

    run(client, settings, Sim(), scenario)


def test_an_expected_refusal_of_a_detached_gesture_is_not_logged(client, settings, monkeypatch,
                                                                 caplog):
    async def body(_gesture):
        await asyncio.sleep(0.05)
        raise GestureError(409, "wrong_state", "x")

    probe(monkeypatch, body)

    async def scenario(h):
        with caplog.at_level(logging.DEBUG):
            waiting = asyncio.create_task(h.worker.gesture(1, "probe"))
            await asyncio.sleep(0)
            waiting.cancel()
            await until(lambda: not h.worker._gestures, "the gesture ended")
        assert [r for r in caplog.records if r.name == "nexus.chats"] == []

    run(client, settings, Sim(), scenario)


# --- a commit is never masked --------------------------------------------------------------


def test_a_later_timeout_keeps_the_committed_state(client, settings, monkeypatch):
    async def body(gesture):
        await gesture.write(lambda _s: 1, lambda _r: DONE)
        gesture.effect(UNKNOWN)  # an older known state must not win over the commit
        async with gesture.exchange():
            raise GatewayError("gateway_timeout")

    probe(monkeypatch, body)

    async def scenario(h):
        assert await h.worker.gesture(1, "probe") == DONE

    run(client, settings, Sim(), scenario)


def test_a_later_cut_without_a_known_state_keeps_the_commit_too(client, settings, monkeypatch):
    async def body(gesture):
        await gesture.write(lambda _s: 1, lambda _r: DONE)
        async with gesture.exchange():
            raise GatewayError("gateway_down")

    probe(monkeypatch, body)

    async def scenario(h):
        assert await h.worker.gesture(1, "probe") == DONE

    run(client, settings, Sim(), scenario)


def test_a_second_write_that_records_nothing_keeps_the_first_commit(client, settings,
                                                                    monkeypatch):
    inside, release = threading.Event(), threading.Event()

    def second(_session):
        inside.set()
        release.wait(5)
        return 0

    async def body(gesture):
        await gesture.write(lambda _s: 1, lambda _r: DONE)
        await gesture.write(second, lambda _r: None)  # lost the race: nothing recorded
        raise AssertionError("cancelled in the second write")

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.to_thread(inside.wait, 5)
        stopping = asyncio.create_task(h.worker.stop())
        await asyncio.sleep(0.1)
        release.set()
        assert await task == DONE  # not a 503 "stopping"
        await stopping

    run(client, settings, Sim(), scenario)


def test_a_failure_after_a_commit_is_answered_with_the_commit(client, settings, monkeypatch,
                                                              caplog):
    async def body(gesture):
        await gesture.write(lambda _s: 1, lambda _r: DONE)

        def broken(_session):
            raise RuntimeError("bug")

        await gesture.write(broken)

    probe(monkeypatch, body)

    async def scenario(h):
        with caplog.at_level(logging.DEBUG):
            assert await h.worker.gesture(1, "probe") == DONE
        lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
        assert lines == ["chat : geste échoué (RuntimeError)"]

    run(client, settings, Sim(), scenario)


# --- a write that fails while the worker stops -----------------------------------------------


def stopped_write(client, settings, monkeypatch, *, effect: bool, opened: bool = False):
    inside, release = threading.Event(), threading.Event()

    def work(_session):
        inside.set()
        release.wait(5)
        raise RuntimeError("write failed")

    async def body(gesture):
        if opened:
            await gesture.open(SID)
        if effect:
            gesture.effect(UNKNOWN)
        await gesture.write(work, lambda _r: DONE)

    probe(monkeypatch, body)
    outcome = []
    methods = []

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.to_thread(inside.wait, 5)
        stopping = asyncio.create_task(h.worker.stop())
        await asyncio.sleep(0.1)
        release.set()
        try:
            outcome.append(await task)
        except BaseException as error:  # noqa: BLE001
            outcome.append(error)
        await stopping
        methods.extend(h.methods())

    run(client, settings, Sim(), scenario)
    return outcome[0] if not opened else (outcome[0], methods)


def test_a_write_that_fails_after_an_effect_while_stopping_is_a_202(
        client, settings, monkeypatch, caplog):
    with caplog.at_level(logging.DEBUG):
        found = stopped_write(client, settings, monkeypatch, effect=True)
    assert found == Outcome("unknown", "reply_timeout", status=202)
    assert "chat : écriture de geste échouée à l'arrêt (RuntimeError)" in caplog.text


def test_a_write_that_fails_without_effect_while_stopping_lets_the_error_rise(
        client, settings, monkeypatch):
    found = stopped_write(client, settings, monkeypatch, effect=False)
    assert isinstance(found, RuntimeError)


# --- the cleanup and the bound ---------------------------------------------------------------


def test_no_detach_past_the_bound(client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.2)

    async def body(gesture):
        await gesture.open(SID)
        await asyncio.sleep(0.4)  # outside any exchange: the bound passes
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        assert await h.worker.gesture(1, "probe") == UNKNOWN
        await settled(h)
        assert "session.detach" not in h.methods()

    run(client, settings, Sim(), scenario)


def test_the_detach_is_bounded_to_the_time_left(client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 1.0)
    sim, stuck = Sim(), asyncio.Event()

    async def silent(_ws, _frame):
        await stuck.wait()
        return True

    sim.hooks["session.detach"] = silent

    async def body(gesture):
        await gesture.open(SID)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        loop = asyncio.get_running_loop()
        began = loop.time()
        try:
            assert await h.worker.gesture(1, "probe") == UNKNOWN
            assert loop.time() - began < 3  # not the 15 s of a call
            await settled(h)
        finally:
            stuck.set()

    run(client, settings, sim, scenario)


# --- a stop cancelled twice ------------------------------------------------------------------


def test_a_stop_cancelled_twice_lets_the_gestures_finish_their_cleanup(client, settings,
                                                                       monkeypatch):
    cleaned = []
    real = runner.Run.release

    async def slow(self):
        await asyncio.sleep(0.2)
        cleaned.append(1)
        await real(self)

    monkeypatch.setattr(runner.Run, "release", slow)
    gate = asyncio.Event()

    async def body(gesture):
        await gesture.open(SID)
        await gate.wait()
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await until(lambda: h.open_connections() == 1, "the gesture is attached")
        stopping = asyncio.create_task(h.worker.stop())
        await asyncio.sleep(0.05)
        stopping.cancel()
        await asyncio.sleep(0.05)
        stopping.cancel()  # the second one reaches the join of the gestures
        with pytest.raises(asyncio.CancelledError):
            await stopping
        assert cleaned == [1]
        await settled(h)
        await failure(task)

    run(client, settings, Sim(), scenario)


# --- the hand-off of the connection ----------------------------------------------------------


def test_a_handed_off_connection_is_neither_detached_nor_closed_by_the_gesture(
        client, settings, monkeypatch):
    kept = []

    async def body(gesture):
        await gesture.open(SID)
        kept.append(gesture.handoff())
        assert gesture.link is None
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        assert await h.worker.gesture(1, "probe") == UNKNOWN
        await asyncio.sleep(0.1)  # a socket the gesture closed would be seen closed by now
        assert h.open_connections() == 1  # read while the fake server is alive
        assert "session.detach" not in h.methods()
        await kept[0].close()  # the new owner closes it
        await settled(h)

    run(client, settings, Sim(), scenario)


def test_handoff_without_a_connection_or_twice_is_a_programming_error(client, settings,
                                                                      monkeypatch):
    seen = []

    async def body(gesture):
        with pytest.raises(ValueError):
            gesture.handoff()  # before `open`
        await gesture.open(SID)
        gesture.handoff()
        with pytest.raises(ValueError):
            gesture.handoff()  # the link is gone already
        seen.append(1)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        await h.worker.gesture(1, "probe")
        assert seen == [1]
        # the connection left the run; this test closes the sockets it opened
        for ws in list(h.gateway.live):
            await ws.close()
        await settled(h)

    run(client, settings, Sim(), scenario)


# --- last round: the bound before an exchange, the close under a stop, a write that fails ----


def test_no_frame_leaves_once_the_bound_has_passed(client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.2)

    async def body(gesture):
        await gesture.open(SID)
        await asyncio.sleep(0.4)  # a long write: the bound passes outside any exchange
        async with gesture.exchange():
            await shapes.receipt(gesture.link.conn, gesture.link.opened.live_id, "adm-1")
        raise AssertionError("not reached")

    probe(monkeypatch, body)

    async def scenario(h):
        error = await failure(h.worker.gesture(1, "probe"))
        assert refusal(error) == (503, "gateway_timeout")
        assert "prompt.receipt" not in h.methods()

    run(client, settings, Sim(), scenario)


def test_an_exchange_past_the_bound_keeps_the_commit_or_the_known_state(
        client, settings, monkeypatch):
    monkeypatch.setattr(runner, "GESTURE_SECONDS", 0.2)

    async def after_commit(gesture):
        await gesture.write(lambda _s: 1, lambda _r: DONE)
        await asyncio.sleep(0.3)
        async with gesture.exchange():
            raise AssertionError("no exchange starts")

    async def after_effect(gesture):
        gesture.effect(UNKNOWN)
        await asyncio.sleep(0.3)
        async with gesture.exchange():
            raise AssertionError("no exchange starts")

    async def scenario(h):
        probe(monkeypatch, after_commit)
        assert await h.worker.gesture(1, "probe") == DONE
        probe(monkeypatch, after_effect)
        assert await h.worker.gesture(1, "probe") == Outcome("unknown", "reply_timeout",
                                                             status=202)

    run(client, settings, Sim(), scenario)


def test_a_stop_during_the_close_still_closes_the_socket(client, settings, monkeypatch):
    # The gateway stops reading after the detach, so the closing handshake waits for its
    # timeout: a stop that cancels the gesture there must not leave the transport open.
    sim, paused = Sim(), asyncio.Event()

    async def after_detach(ws, _frame):
        ws.transport.pause_reading()
        paused.set()
        return False

    sim.hooks["session.detach"] = after_detach

    sockets = []

    async def body(gesture):
        await gesture.open(SID)
        sockets.append(gesture.link.conn._ws)
        return UNKNOWN

    probe(monkeypatch, body)

    async def scenario(h):
        task = asyncio.create_task(h.worker.gesture(1, "probe"))
        await asyncio.wait_for(paused.wait(), 5)
        await asyncio.sleep(0.2)  # the gesture is in `close`, waiting for the peer
        await h.worker.stop()
        # The peer reads nothing any more: only our own state tells whether we closed it.
        assert sockets[0].state is State.CLOSED
        assert await task == UNKNOWN

    run(client, settings, sim, scenario)


def broken_first_write(client, settings, monkeypatch, *, confirmed: bool, effect: bool = True):
    async def body(gesture):
        if effect:
            gesture.effect(UNKNOWN)
        if confirmed:
            gesture.confirm()

        def broken(_session):
            raise RuntimeError("write failed")

        await gesture.write(broken, lambda _r: DONE)

    probe(monkeypatch, body)
    seen = []

    async def scenario(h):
        try:
            seen.append(await h.worker.gesture(1, "probe"))
        except Exception as error:  # noqa: BLE001
            seen.append(error)

    run(client, settings, Sim(), scenario)
    return seen[0]


def test_a_write_that_fails_after_a_confirmed_effect_is_a_202_with_the_known_state(
        client, settings, monkeypatch, caplog):
    with caplog.at_level(logging.DEBUG):
        found = broken_first_write(client, settings, monkeypatch, confirmed=True)
    assert found == Outcome("unknown", "reply_timeout", status=202)
    assert "chat : geste échoué (RuntimeError)" in caplog.text


@pytest.mark.parametrize(("confirmed", "effect"), [(False, True), (False, False)])
def test_a_write_that_fails_without_a_confirmed_effect_lets_the_error_rise(
        client, settings, monkeypatch, confirmed, effect):
    found = broken_first_write(client, settings, monkeypatch, confirmed=confirmed,
                               effect=effect)
    assert isinstance(found, RuntimeError)


@pytest.mark.parametrize("effect", [False, True])
def test_a_write_that_fails_while_stopping_closes_the_socket_without_detach(
        client, settings, monkeypatch, effect):
    found, methods = stopped_write(client, settings, monkeypatch, effect=effect, opened=True)
    assert (isinstance(found, RuntimeError)) is (not effect)
    assert "session.detach" not in methods  # cancelled: the socket is closed, nothing is sent
