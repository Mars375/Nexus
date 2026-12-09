"""The attached wait of an admitted chat message (plan lot 2 PR 3d, G24; cases D11 to D17, D20,
and the branches the plan leaves open), against the scripted Hermes of `worker_support`.

The sockets are real (the fake gateway runs in the loop of each test); the intervals of the
waiter are shortened, and its deadline is a persistent instant moved by `admitted_at`."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from chats_support import chat_settings, forbid_processes, scalar
from worker_support import (
    AID,
    BODY,
    SID,
    FakeClock,
    Rig,
    Sim,
    assistant_row,
    seed_wait,
    user_row,
)

from nexus.chats import turns, waiter
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.settings import ChatSettings
from nexus.chats.waiter import Waiter
from nexus.conversations import refs


@pytest.fixture
def settings(tmp_path):
    return chat_settings(tmp_path, chats=ChatSettings(hermes_gateway=True, reply_max_minutes=1))


@pytest.fixture(autouse=True)
def short_intervals(monkeypatch):
    monkeypatch.setattr(waiter, "RECEIPT_SECONDS", 0.05)
    monkeypatch.setattr(waiter, "RECONNECT_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


START = datetime(2026, 12, 8, 10, 0, 0, 123456, tzinfo=UTC)


def drive(client, settings, sim, mid, scenario=None, *, clock=None, attach_errors=(),
          **gateway):
    """Run one waiter to its end (10 s at most); `scenario(rig, task)` runs beside it."""
    async def main() -> Rig:
        async with Rig(client, settings, sim, **gateway) as rig:
            rig.attach_errors = list(attach_errors)
            task = asyncio.create_task(Waiter(rig.env(clock), mid).run())
            side = asyncio.create_task(scenario(rig, task)) if scenario else None
            await asyncio.wait_for(task, 10)
            if side is not None:
                await side
            return rig
    return asyncio.run(main())


def state(client, mid) -> tuple:
    return (scalar(client, "SELECT state FROM chat_messages WHERE id = :i", i=mid),
            scalar(client, "SELECT state_code FROM chat_messages WHERE id = :i", i=mid))


def inbound(client) -> int:
    return scalar(client, "SELECT count(*) FROM chat_messages WHERE direction = 'in'")


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


# --- D11, D13: what concludes a turn ----------------------------------------------------


def test_started_never_concludes_then_terminal_stores_every_row(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "queued"}, {"status": "started"}, {"status": "started"},
                    {"status": "terminal", "outcome": "completed"}]
    _chat, mid = seed_wait(client, sim, replies=("début", "fin"))  # rows already follow ours
    seen = []

    async def watch(ws, _frame):  # the state in the database at each receipt
        seen.append(await asyncio.to_thread(state, client, mid))
        return False

    sim.hooks["prompt.receipt"] = watch
    drive(client, settings, sim, mid)
    assert seen == [("admitted", None)] * 4 and sim.polls == 4
    assert state(client, mid) == ("answered", None) and inbound(client) == 2


@pytest.mark.parametrize(("outcome", "expected", "partial"), [
    ("failed", ("failed_after_submit", "turn_failed"), 1),
    ("interrupted", ("cancelled", "turn_interrupted"), 1),
    ("completed", ("answered", None), 1),
    ("exploded", ("failed_after_submit", "turn_outcome_unknown"), 1),
])
def test_terminal_outcomes(client, settings, outcome, expected, partial):
    sim = Sim()
    sim.receipts = [{"status": "terminal", "outcome": outcome}]
    _chat, mid = seed_wait(client, sim, replies=("partielle",))
    drive(client, settings, sim, mid)
    assert state(client, mid) == expected and inbound(client) == partial


def test_a_normal_end_reads_the_turn_then_detaches_and_closes(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim)
    rig = drive(client, settings, sim, mid)
    assert rig.methods() == ["runtime.describe", "session.resume", "prompt.receipt",
                             "session.transcript", "session.transcript", "session.detach"]
    assert not rig.gateway.live and rig.gateway.connections == 1


# --- D14: ambiguity stores nothing ----------------------------------------------------------


def test_a_foreign_user_row_stores_nothing(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim)
    sim.sessions[SID].append(user_row(99, BODY))  # the same text, from another surface
    drive(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "foreign_rows") and inbound(client) == 0


def test_too_many_pages_cannot_be_attributed(client, settings, monkeypatch):
    monkeypatch.setattr(waiter, "PAGES_MAX", 1)
    sim = Sim()
    _chat, mid = seed_wait(client, sim)
    drive(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "foreign_rows") and inbound(client) == 0


# --- D12: the turn is lost, or the deadline comes ----------------------------------------


def test_a_receipt_unknown_is_turn_lost(client, settings, caplog):
    sim = Sim()
    sim.receipts = [{"status": "started"}, {"status": "unknown"}]
    _chat, mid = seed_wait(client, sim)
    with caplog.at_level(logging.INFO, logger="nexus.chats"):
        drive(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "turn_lost") and inbound(client) == 0
    assert [r.getMessage() for r in caplog.records] == [
        f"chat : {refs.chat_message_ref(mid)} → unknown (turn_lost)"]


def test_the_deadline_is_anchored_on_admitted_at_and_survives_a_restart(client, settings):
    # Past the deadline at the start (a restart): `reply_timeout` at once, nothing opened.
    sim = Sim()
    _chat, mid = seed_wait(client, sim, ago=61)
    rig = drive(client, settings, sim, mid)
    assert state(client, mid) == ("unknown", "reply_timeout")
    assert rig.attaches == [] and rig.gateway.connections == 0


def expire_after(sim, clock, polls=2):
    async def scenario(_rig, _task):
        while sim.polls < polls:
            await asyncio.sleep(0.01)
        clock.at = START + timedelta(minutes=2)
    return scenario


def advancing(clock, to):
    """A hook that moves the clock (the read took that long), then lets the call go on."""
    async def hook(_ws, _frame):
        clock.at = to
        return False
    return hook


@pytest.mark.parametrize("method", ["prompt.receipt", "session.transcript"])
def test_a_turn_concluded_after_the_deadline_is_not_answered(client, settings, method):
    # The deadline bounds the whole wait: a terminal receipt, or the rows, that come back after
    # `admitted_at + 1 minute` write nothing but `reply_timeout`.
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    sim.hooks[method] = advancing(clock, START + timedelta(minutes=1, microseconds=1))
    drive(client, settings, sim, mid, clock=clock)
    assert state(client, mid) == ("unknown", "reply_timeout") and inbound(client) == 0


@pytest.mark.parametrize("method", ["prompt.receipt", "session.transcript"])
def test_a_turn_concluded_just_before_the_deadline_is_answered(client, settings, method):
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    sim.hooks[method] = advancing(clock, START + timedelta(minutes=1, microseconds=-1))
    drive(client, settings, sim, mid, clock=clock)
    assert state(client, mid) == ("answered", None) and inbound(client) == 1


def test_a_held_turn_ends_in_reply_timeout(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)
    drive(client, settings, sim, mid, expire_after(sim, clock), clock=clock)
    assert state(client, mid) == ("unknown", "reply_timeout") and sim.polls >= 2


def test_the_deadline_counts_in_utc_across_the_autumn_change(client, settings):
    # 02:15 at +02:00 (first pass) is 00:15 UTC: wall-clock arithmetic in Paris time would put
    # the end of the 60 minutes two hours later.
    hour = replace(settings, chats=ChatSettings(hermes_gateway=True, reply_max_minutes=60))
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    start = datetime.fromisoformat("2026-10-25T02:15:00.123456+02:00")
    _chat, mid = seed_wait(client, sim, at=start)
    drive(client, hour, sim, mid, clock=FakeClock(start + timedelta(minutes=61)))
    assert state(client, mid) == ("unknown", "reply_timeout")
    _chat, other = seed_wait(client, sim, at=start, sid="20261208_101500_d4e5f6")
    sim.receipts = [{"status": "started"}, {"status": "terminal", "outcome": "completed"}]
    drive(client, hour, sim, other, clock=FakeClock(start + timedelta(minutes=59)))
    assert state(client, other) == ("answered", None)  # 59 minutes in: still waiting


# --- D15: a cut ----------------------------------------------------------------------------


def test_a_cut_reconnects_with_a_new_attach_and_resume(client, settings, monkeypatch):
    monkeypatch.setattr(waiter, "RECONNECT_SECONDS", 0.3)
    sim = Sim()
    _chat, mid = seed_wait(client, sim)
    cut = []

    async def cut_once(ws, _frame):
        if cut:
            return False
        cut.append(1)
        await ws.close()  # no answer: the connection of the wait is lost
        return True

    sim.hooks["prompt.receipt"] = cut_once
    rig = drive(client, settings, sim, mid)
    assert state(client, mid) == ("answered", None) and inbound(client) == 1
    assert len(rig.attaches) == 2 and sim.resumes == 2
    assert rig.attaches[1] - rig.attaches[0] >= 0.29  # monotonic: at most one per interval


def test_reconnection_is_throttled_while_the_gateway_is_down(client, settings, monkeypatch):
    monkeypatch.setattr(waiter, "RECONNECT_SECONDS", 0.3)
    sim = Sim()
    _chat, mid = seed_wait(client, sim)

    async def scenario(rig, _task):
        rig.attach_errors = [GatewayError("gateway_down")] * 3

    rig = drive(client, settings, sim, mid, scenario)
    gaps = [b - a for a, b in zip(rig.attaches, rig.attaches[1:], strict=False)]
    assert len(rig.attaches) >= 2 and all(gap >= 0.29 for gap in gaps)
    assert state(client, mid)[0] in ("answered", "unknown")


def test_a_permanent_code_on_reconnect_is_retried_until_the_deadline(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)

    async def expire(rig, _task):  # after three failed reconnections, the deadline comes
        while len(rig.attaches) < 3:
            await asyncio.sleep(0.01)
        clock.at = START + timedelta(minutes=2)

    rig = drive(client, settings, sim, mid, expire, clock=clock,
                attach_errors=[GatewayError("gateway_outdated")] * 100)
    assert len(rig.attaches) >= 3 and sim.resumes == 0
    assert state(client, mid) == ("unknown", "reply_timeout") and inbound(client) == 0


# --- D16: questions of the server ---------------------------------------------------------


def questions_then_answer(sim):
    asked = []

    async def ask(ws, _frame):
        if not asked:
            asked.append(1)
            await Sim.ask(ws, "approval")
            await Sim.ask(ws, "sudo")
        return False

    sim.hooks["prompt.receipt"] = ask


def refused(rig) -> list[dict]:
    return [f for f in rig.gateway.frames if "method" not in f]


def test_questions_are_refused_while_waiting(client, settings, caplog):
    sim = Sim()
    questions_then_answer(sim)
    _chat, mid = seed_wait(client, sim)
    with caplog.at_level(logging.INFO, logger="nexus.chats"):
        rig = drive(client, settings, sim, mid)
    frames = refused(rig)
    assert len(frames) == 2 and all("result" not in f for f in frames)
    assert all(f["error"]["code"] == -32601 for f in frames)
    assert [r.getMessage() for r in caplog.records] == [
        f"chat : {refs.chat_message_ref(mid)} : 2 questions de la passerelle refusées"]
    assert state(client, mid) == ("answered", None)


def test_a_turn_held_by_a_question_ends_in_reply_timeout(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    questions_then_answer(sim)
    _chat, mid = seed_wait(client, sim, at=START)
    clock = FakeClock(START)

    async def expire(_rig, _task):  # once both questions were asked and refused
        while sim.polls < 2:
            await asyncio.sleep(0.01)
        clock.at = START + timedelta(minutes=2)

    rig = drive(client, settings, sim, mid, expire, clock=clock)
    assert state(client, mid) == ("unknown", "reply_timeout")
    assert len(refused(rig)) == 2 and all("result" not in f for f in refused(rig))


# --- D17: a restart resumes the wait without sending ----------------------------------------


def test_a_resumed_wait_never_sends(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim, before=(user_row(1, "avant"), assistant_row(2, "ok")))
    rig = drive(client, settings, sim, mid)
    methods = rig.methods()
    assert methods[:2] == ["runtime.describe", "session.resume"]
    assert "prompt.submit" not in methods and "session.create" not in methods
    assert state(client, mid) == ("answered", None) and inbound(client) == 1
    submitted = [f for f in rig.gateway.frames if f.get("method") == "session.resume"]
    assert submitted[0]["params"] == {"session_id": SID, "omit_messages": True}
    assert rig.gateway.frames[2]["params"]["admission_id"] == AID


# --- D20 and the gestures --------------------------------------------------------------------


def test_abandon_wins_over_a_late_answer(client, settings):
    # The gesture commits between the read of the rows and the final write of the waiter.
    sim = Sim()
    _chat, mid = seed_wait(client, sim)

    def gesture():
        with client.app.state.sessionmaker() as session:
            assert turns.wait_unknown(session, mid, AID, "turn_lost")
        with client.app.state.sessionmaker() as session:
            assert turns.abandon(session, mid)

    async def competing(_ws, _frame):
        if sim.transcripts == 0:  # the first page, before the waiter has anything to write
            await asyncio.to_thread(gesture)
        return False

    sim.hooks["session.transcript"] = competing
    before = scalar(client, "SELECT message_count FROM chat_threads")
    drive(client, settings, sim, mid)
    assert state(client, mid) == ("abandoned", "turn_lost") and inbound(client) == 0
    assert scalar(client, "SELECT message_count FROM chat_threads") == before


@pytest.mark.parametrize("seeded", ["unknown", "abandoned", "answered"])
def test_a_gesture_ends_the_wait_without_writing(client, settings, seeded):
    sim = Sim()
    _chat, mid = seed_wait(client, sim, state=seeded)
    rig = drive(client, settings, sim, mid)
    assert state(client, mid)[0] == seeded and inbound(client) == 0
    assert rig.attaches == [] and rig.gateway.connections == 0


def test_a_gesture_during_the_wait_stops_it(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim)

    async def abandon_later(_rig, task):
        while sim.polls < 2:
            await asyncio.sleep(0.01)
        await asyncio.to_thread(_gesture, client, mid)

    drive(client, settings, sim, mid, abandon_later)
    assert state(client, mid) == ("abandoned", "turn_lost") and inbound(client) == 0


def _gesture(client, mid):
    with client.app.state.sessionmaker() as session:
        assert turns.wait_unknown(session, mid, AID, "turn_lost")
    with client.app.state.sessionmaker() as session:
        assert turns.abandon(session, mid)


# --- what the plan leaves open: a refusal stays a wait -----------------------------------------


def test_a_refused_receipt_leaves_the_message_admitted(client, settings):
    sim = Sim()
    sim.refuse["prompt.receipt"] = "queue_full"
    _chat, mid = seed_wait(client, sim)
    drive(client, settings, sim, mid)
    assert sim.polls == 1 and state(client, mid) == ("answered", None)  # asked again, answered


def test_an_unreadable_transcript_is_read_again_at_the_next_receipt(client, settings):
    sim = Sim()
    sim.refuse["session.transcript"] = "not_found"
    _chat, mid = seed_wait(client, sim)
    drive(client, settings, sim, mid)
    assert sim.polls == 2 and state(client, mid) == ("answered", None) and inbound(client) == 1


# --- stop and cancel -------------------------------------------------------------------------


def test_cancelling_closes_the_socket_without_detaching(client, settings):
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim)

    async def main():
        async with Rig(client, settings, sim) as rig:
            task = asyncio.create_task(Waiter(rig.env(), mid).run())
            while sim.polls < 2:
                await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            for _ in range(200):  # the gateway sees the close
                if not rig.gateway.live:
                    break
                await asyncio.sleep(0.01)
            rig.open_at_end = len(rig.gateway.live)  # before the server itself closes them
            return rig

    rig = asyncio.run(main())
    assert rig.open_at_end == 0 and "session.detach" not in rig.methods()
    assert state(client, mid) == ("admitted", None) and inbound(client) == 0


def test_a_stopping_worker_ends_the_wait_in_silence(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim)

    async def main():
        rig = Rig(client, settings, sim)
        rig.db.stop()
        async with rig:
            await asyncio.wait_for(Waiter(rig.env(), mid).run(), 10)
        return rig

    rig = asyncio.run(main())
    assert rig.attaches == [] and state(client, mid) == ("admitted", None)


# --- nothing received or secret in the logs --------------------------------------------------


def test_logs_never_hold_a_body_an_id_or_the_ticket(client, settings, caplog):
    sim = Sim()
    questions_then_answer(sim)
    _chat, mid = seed_wait(client, sim, replies=("réponse secrète",))
    with caplog.at_level(logging.DEBUG):
        rig = drive(client, settings, sim, mid)
    text = "\n".join(r.getMessage() + repr(r.args) for r in caplog.records)
    for forbidden in (BODY, "réponse secrète", SID, AID, rig.ticket, "127.0.0.1",
                      str(rig.gateway.port)):
        assert forbidden not in text


def test_stopping_with_an_open_connection_closes_it_without_detaching(client, settings):
    # `Db.stop` while the wait holds a connection: the next read raises `Stopping`; the shutdown
    # invariant is the same as a cancellation (socket closed, no `session.detach`).
    sim = Sim()
    sim.receipts = [{"status": "started"}]
    _chat, mid = seed_wait(client, sim)

    async def main():
        async with Rig(client, settings, sim) as rig:
            task = asyncio.create_task(Waiter(rig.env(), mid).run())
            while sim.polls < 2:
                await asyncio.sleep(0.01)
            rig.db.stop()
            await asyncio.wait_for(task, 5)
            for _ in range(200):
                if not rig.gateway.live:
                    break
                await asyncio.sleep(0.01)
            rig.open_at_end = len(rig.gateway.live)  # before the server itself closes them
            return rig

    rig = asyncio.run(main())
    assert rig.open_at_end == 0 and "session.detach" not in rig.methods()
    assert state(client, mid) == ("admitted", None) and inbound(client) == 0


def test_cancelling_during_the_detach_still_closes_the_socket(client, settings):
    sim = Sim()
    _chat, mid = seed_wait(client, sim)
    async def main():
        asked = asyncio.Event()

        async def never_answer_detach(_ws, _frame):
            asked.set()
            return True  # no answer: the waiter stays in its detach

        sim.hooks["session.detach"] = never_answer_detach
        async with Rig(client, settings, sim) as rig:
            task = asyncio.create_task(Waiter(rig.env(), mid).run())
            await asyncio.wait_for(asked.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            for _ in range(200):
                if not rig.gateway.live:
                    break
                await asyncio.sleep(0.01)
            rig.open_at_end = len(rig.gateway.live)  # before the server itself closes them
            return rig, task

    rig, task = asyncio.run(main())
    assert rig.open_at_end == 0 and task.done()
    assert state(client, mid) == ("answered", None)  # the turn itself was already written
