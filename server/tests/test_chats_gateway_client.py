"""The WebSocket client of the Hermes gateway (plan lot 2 PR 3b, G7, G8; cases B1 to B11).

The gateway is `gateway_support.FakeGateway`, in the loop of the test (`asyncio.run`: no
pytest-asyncio), or a bare `RawServer` for what `websockets` would not do. No real Hermes.
Tickets and markers are built at run time.
"""

import asyncio
import json
import logging
import time

import pytest
from chats_support import marker
from gateway_support import (
    PROTOCOL,
    FakeGateway,
    RawServer,
    accept_then_mute,
    closed_port,
    never_answer,
    ticket,
)

from nexus.chats import gateway_client
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gateway_client import ALLOWED, ForbiddenMethod, RpcRefused

NINE = {"runtime.describe", "session.create", "session.resume", "session.detach",
        "prompt.submit", "prompt.receipt", "session.transcript", "session.interrupt",
        "prompt.resolve_unknown"}
QUESTIONS = ["sudo", "secret", "vault.code", "vault.unlock_prompt", "approval", "clarify",
             "zz.unknown"]


def run(scenario):
    return asyncio.run(scenario)


def leaks(text: str, value: str) -> bool:
    return value in text or value[2:] in text


def chain(error: BaseException) -> str:
    """Everything an exception shows, through its causes and contexts."""
    shown, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        shown += [str(error), repr(error), repr(error.args)]
        error = error.__cause__ or error.__context__
    return " ".join(shown)


def frame(ident, **body) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": ident} | body)


def result(value):
    async def respond(ws, call):
        await ws.send(frame(call["id"], result=value))
    return respond


async def silent(_ws, _call) -> None:
    return None


async def failure(gateway: FakeGateway | RawServer, method="runtime.describe", params=None):
    """The `GatewayError` of one connection and one call (or of the connection itself)."""
    with pytest.raises(GatewayError) as caught:
        async with await gateway_client.connect(gateway.attach(ticket())) as conn:
            await conn.call(method, params or {})
    return caught.value


async def wait_for(condition, seconds=3.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "condition jamais remplie"
        await asyncio.sleep(0.01)


# B1 ---------------------------------------------------------------------------------------

def test_allowed_is_exactly_the_nine_methods():
    assert ALLOWED == NINE


@pytest.mark.parametrize("method", ["shell.exec", "client.capabilities", "config.set",
                                    "prompt.submit ", "Prompt.submit", ""])
def test_a_method_off_the_list_never_leaves(method):
    async def scenario():
        async with FakeGateway(result({})) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                with pytest.raises(ForbiddenMethod):
                    await conn.call(method, {})
                assert await conn.call("runtime.describe", {}) == {}
        return gateway

    gateway = run(scenario())
    assert gateway.frames == [{"jsonrpc": "2.0", "id": 1, "method": "runtime.describe",
                               "params": {}}]  # no frame, and no id spent
    assert issubclass(ForbiddenMethod, AssertionError)


# B2 ---------------------------------------------------------------------------------------

def test_frames_carry_only_listed_methods_and_keys():
    async def scenario():
        async with FakeGateway(result({"ok": True})) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                for method in sorted(NINE):
                    await conn.call(method, {"session_id": "s"})
        return gateway

    gateway = run(scenario())
    assert [f["id"] for f in gateway.frames] == list(range(1, 10))
    for sent in gateway.frames:
        assert set(sent) == {"jsonrpc", "id", "method", "params"}
        assert sent["jsonrpc"] == "2.0" and sent["method"] in ALLOWED
        assert sent["params"] == {"session_id": "s"}


# B3 ---------------------------------------------------------------------------------------

def ask_all(then_answer: bool):
    async def respond(ws, call):
        if then_answer:
            await ws.send(frame(call["id"], result="ok"))
        for n, method in enumerate(QUESTIONS):
            ident = 900 + n if n % 2 else f"q-{n}"
            await ws.send(frame(ident, method=method, params={"command": "rm -rf /"}))
        if not then_answer:
            await ws.send(frame(call["id"], result="ok"))
    return respond


@pytest.mark.parametrize("during", ["call", "idle"])
def test_server_requests_get_method_not_found(during):
    async def scenario():
        async with FakeGateway(ask_all(then_answer=during == "idle")) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                assert await conn.call("runtime.describe", {}) == "ok"
                if during == "idle":
                    await conn.idle(0.3)
                refused = conn.refused_questions
        return gateway, refused

    gateway, refused = run(scenario())
    replies = [f for f in gateway.frames if "method" not in f]
    assert refused == len(QUESTIONS) == len(replies)
    expected = [900 + n if n % 2 else f"q-{n}" for n in range(len(QUESTIONS))]
    assert [r["id"] for r in replies] == expected
    for reply in replies:
        assert "result" not in reply
        assert reply["error"]["code"] == -32601 and set(reply) == {"jsonrpc", "id", "error"}


@pytest.mark.parametrize("ident", [[1], {"a": 1}, True, 1.5, "x" * 257])
def test_a_question_with_a_strange_id_breaks_the_protocol(ident):
    async def respond(ws, _call):
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": ident, "method": "approval"}))

    async def scenario():
        async with FakeGateway(respond) as gateway:
            return await failure(gateway), gateway

    error, gateway = run(scenario())
    assert error.code == "gateway_protocol"
    assert [f for f in gateway.frames if "method" not in f] == []  # never answered


# B4 ---------------------------------------------------------------------------------------

def test_events_are_neither_kept_nor_logged(caplog):
    caplog.set_level(logging.DEBUG)
    mark = marker()

    async def respond(ws, call):
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "event",
                                  "params": {"type": "message.delta", "text": mark}}))
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "message.delta", "id": None,
                                  "params": {"text": mark}}))
        await ws.send(frame(call["id"], result={"ok": True}))

    async def scenario():
        async with FakeGateway(respond) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                got = await conn.call("runtime.describe", {})
                return got, conn.refused_questions, repr(conn) + repr(vars(conn))

    got, refused, shown = run(scenario())
    assert got == {"ok": True} and refused == 0
    assert mark not in shown and mark not in caplog.text


# B5 ---------------------------------------------------------------------------------------

def test_handshake_has_no_origin_and_no_proxy(monkeypatch):
    dead = f"http://127.0.0.1:{closed_port()}"
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "WS_PROXY"):
        monkeypatch.setenv(name, dead)
    value = ticket()

    async def scenario():
        async with FakeGateway(result({})) as gateway:
            async with await gateway_client.connect(gateway.attach(value)) as conn:
                await conn.call("runtime.describe", {})
        return gateway

    gateway = run(scenario())
    [headers] = gateway.handshakes
    assert "origin" not in headers
    assert headers["sec-websocket-protocol"] == [f"{PROTOCOL}, {value}"]
    assert gateway.paths == ["/api/ws"]


# B6 ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("choose", ["other-protocol", None, "ticket"])
def test_wrong_subprotocol_closes(choose, caplog):
    caplog.set_level(logging.DEBUG)
    value = ticket()

    async def scenario():
        async with FakeGateway(result({}), choose=choose) as gateway:
            with pytest.raises(GatewayError) as caught:
                await gateway_client.connect(gateway.attach(value))
            await wait_for(lambda: gateway.closed == 1)
            return caught.value, gateway

    error, gateway = run(scenario())
    assert error.code == "gateway_protocol" and gateway.frames == []
    assert not leaks(chain(error) + caplog.text, value)


# B7 ---------------------------------------------------------------------------------------

def test_handshake_refused_or_port_closed_is_down():
    async def scenario():
        async with FakeGateway(status=401) as refusing:
            refused = await failure(refusing)
        closed = RawServer(never_answer)
        closed.port = closed_port()
        return refused, await failure(closed)

    for error in run(scenario()):
        assert error.code == "gateway_down"


def test_handshake_without_answer_times_out(monkeypatch):
    monkeypatch.setattr(gateway_client, "OPEN_SECONDS", 0.3)

    async def scenario():
        async with RawServer(never_answer) as server:
            started = time.monotonic()
            error = await failure(server)
            return error, time.monotonic() - started

    error, elapsed = run(scenario())
    assert error.code == "gateway_timeout" and 0.25 <= elapsed < 3


def test_a_redirect_is_never_followed():
    async def scenario():
        async with FakeGateway(result({})) as elsewhere:
            async with FakeGateway(status=302, location=elsewhere.url) as gateway:
                error = await failure(gateway)
            return error, elsewhere

    error, elsewhere = run(scenario())
    assert error.code == "gateway_down"
    assert elsewhere.handshakes == [] and elsewhere.connections == 0


def test_handshake_failures_never_carry_the_ticket(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(gateway_client, "OPEN_SECONDS", 0.3)
    value = ticket()

    async def one(gateway) -> GatewayError:
        with pytest.raises(GatewayError) as caught:
            await gateway_client.connect(gateway.attach(value))
        return caught.value

    async def scenario():
        errors = []
        for options in ({"status": 401}, {"status": 500}, {"choose": None},
                        {"choose": "ticket"}, {"choose": "other"}):
            async with FakeGateway(**options) as gateway:
                errors.append(await one(gateway))
        async with RawServer(never_answer) as server:
            errors.append(await one(server))
        return errors

    for error in run(scenario()):
        assert error.__cause__ is None and error.__context__ is None
        assert not leaks(chain(error), value)
    assert not leaks(caplog.text, value)


# B8 ---------------------------------------------------------------------------------------

MALFORMED = {
    "binary": b'{"jsonrpc": "2.0", "id": 1, "result": {}}',
    "not json": "{nope",
    "array": "[1, 2]",
    "nan": '{"jsonrpc": "2.0", "id": 1, "result": NaN}',
    "infinity": '{"jsonrpc": "2.0", "id": 1, "result": -Infinity}',
    "deep": "[" * 200_000 + "]" * 200_000,
    "both": '{"jsonrpc": "2.0", "id": 1, "result": 1, "error": {}}',
    "neither": '{"jsonrpc": "2.0", "id": 1}',
    "no version": '{"id": 1, "result": {}}',
    "wrong version": '{"jsonrpc": "1.0", "id": 1, "result": {}}',
    "too big": frame(1, result="x" * gateway_client.FRAME_MAX),
}


@pytest.mark.parametrize("name", list(MALFORMED))
def test_malformed_frames(name):
    async def respond(ws, _call):
        await ws.send(MALFORMED[name])

    async def scenario():
        async with FakeGateway(respond) as gateway:
            return await failure(gateway)

    assert run(scenario()).code == "gateway_protocol"


def test_answers_are_matched_by_id_and_type():
    async def respond(ws, call):
        for ident in (True, 1.0, "1", call["id"] + 1, None):
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": ident, "result": "stray"}))
        await ws.send(frame(call["id"], result="mine"))

    async def scenario():
        async with FakeGateway(respond) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                return await conn.call("runtime.describe", {})

    assert run(scenario()) == "mine"


# B9 ---------------------------------------------------------------------------------------

@pytest.mark.parametrize(("error", "reason"), [
    ({"code": 1, "data": {"reason": "queue_full"}}, "queue_full"),
    ({"code": 1, "data": {"reason": "Queue_Full"}}, None),
    ({"code": 1, "data": {"reason": "a" * 41}}, None),
    ({"code": 1, "data": {"reason": "queue-full"}}, None),
    ({"code": 1, "data": {"reason": 3}}, None),
    ({"code": 1, "data": "queue_full"}, None),
    ({"code": 1}, None),
    ("queue_full", None),
])
def test_refusals_keep_only_a_reason_token(error, reason):
    mark = marker()
    if isinstance(error, dict):
        error = error | {"message": mark, "detail": mark}

    async def respond(ws, call):
        if call["method"] == "prompt.submit":
            await ws.send(frame(call["id"], error=error))
        else:
            await ws.send(frame(call["id"], result="still here"))

    async def scenario():
        async with FakeGateway(respond) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                with pytest.raises(RpcRefused) as caught:
                    await conn.call("prompt.submit", {"text": "x"})
                return caught.value, await conn.call("prompt.receipt", {})

    refused, after = run(scenario())
    assert refused.reason == reason and after == "still here"
    assert mark not in chain(refused) + repr(vars(refused))


# B10 --------------------------------------------------------------------------------------

def flood(ws, _call) -> None:
    """Events every 10 ms and never an answer: each frame would reset a per-frame delay."""
    async def events():
        try:
            while True:
                await ws.send(json.dumps({"jsonrpc": "2.0", "method": "event", "params": {}}))
                await ws.send(frame(None, method="approval"))
                await asyncio.sleep(0.01)
        except Exception:  # noqa: BLE001 — the connection went away: the flood ends
            return

    asyncio.get_running_loop().create_task(events())


async def flooding(ws, call) -> None:
    flood(ws, call)


@pytest.mark.parametrize("respond", [silent, flooding], ids=["silent", "flooding"])
def test_call_timeout(respond, monkeypatch):
    monkeypatch.setattr(gateway_client, "CALL_SECONDS", 0.3)
    monkeypatch.setattr(gateway_client, "SUBMIT_SECONDS", 0.9)

    async def timed(method):
        async with FakeGateway(respond) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                started = time.monotonic()
                with pytest.raises(GatewayError) as caught:
                    await conn.call(method, {})
                elapsed = time.monotonic() - started
                with pytest.raises(GatewayError) as after:  # closed on the timeout
                    await conn.call(method, {})
        return caught.value.code, elapsed, after.value.code

    code, elapsed, after = run(timed("runtime.describe"))
    assert code == "gateway_timeout" and 0.25 <= elapsed < 0.85 and after == "gateway_down"
    code, elapsed, _after = run(timed("prompt.submit"))
    assert code == "gateway_timeout" and 0.85 <= elapsed < 3


def test_idle_ends_on_time_under_a_flood():
    async def idle_only():
        async def respond(ws, call):
            await ws.send(frame(call["id"], result={}))
            flood(ws, call)

        async with FakeGateway(respond) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                await conn.call("runtime.describe", {})
                started = time.monotonic()
                await conn.idle(0.3)
                return time.monotonic() - started, conn.refused_questions

    elapsed, refused = run(idle_only())
    assert 0.25 <= elapsed < 1.5 and refused == 0  # `id: null` is an event, not a question


def test_a_cut_during_a_call_or_an_idle_is_down():
    async def cut(ws, _call):
        await ws.close()

    async def scenario():
        async with FakeGateway(cut) as gateway:
            error = await failure(gateway)
        async with FakeGateway(result({})) as gateway:
            async with await gateway_client.connect(gateway.attach(ticket())) as conn:
                await conn.call("runtime.describe", {})
                await gateway.close_all()
                with pytest.raises(GatewayError) as idle:
                    await conn.idle(2)
        return error.code, idle.value.code

    assert run(scenario()) == ("gateway_down", "gateway_down")


def test_close_is_bounded_when_the_peer_never_acknowledges(monkeypatch):
    monkeypatch.setattr(gateway_client, "CLOSE_SECONDS", 0.3)

    async def scenario():
        async with RawServer(accept_then_mute) as server:
            started = time.monotonic()
            error = await failure(server)
            return error.code, time.monotonic() - started

    code, elapsed = run(scenario())
    assert code == "gateway_protocol" and elapsed < 3


# B11 --------------------------------------------------------------------------------------

def test_ticket_and_frames_never_reach_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(logging.getLogger("websockets"), "level", logging.DEBUG)
    value, sent_mark, got_mark = ticket(), marker(), marker()

    async def respond(ws, call):
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "event",
                                  "params": {"text": got_mark}}))
        await ws.send(frame(call["id"], result={"text": got_mark}))

    async def scenario():
        async with FakeGateway(respond) as gateway:
            async with await gateway_client.connect(gateway.attach(value)) as conn:
                await conn.call("prompt.submit", {"text": sent_mark})
                await conn.idle(0.1)
        async with FakeGateway(status=401) as refusing:
            with pytest.raises(GatewayError):
                await gateway_client.connect(refusing.attach(value))
        return gateway.port, refusing.port

    ports = run(scenario())
    for shown in (value, value[2:], sent_mark, got_mark, "ws://", *(f":{p}" for p in ports)):
        assert shown not in caplog.text
    log = gateway_client.WS_LOG
    assert log.propagate is False and log.level > logging.CRITICAL
    # pytest also hangs its capture handlers on loggers that do not propagate: what keeps
    # them empty is the level, whatever the root's.
    assert not log.isEnabledFor(logging.CRITICAL)
    assert any(type(h) is logging.NullHandler for h in log.handlers)


@pytest.mark.parametrize(("rcvd", "sent", "rcvd_then_sent", "expected"), [
    (None, 1009, None, "gateway_protocol"),  # we closed on a frame too big, no answer
    (1000, 1009, False, "gateway_protocol"),  # we closed first, the peer answered
    (1009, 1009, True, "gateway_down"),  # the peer closed with 1009, we only echoed it
    (1000, 1000, True, "gateway_down"),
    (None, None, None, "gateway_down"),  # the connection dropped
])
def test_a_close_is_ours_only_when_we_sent_it_first(rcvd, sent, rcvd_then_sent, expected):
    from websockets.exceptions import ConnectionClosed
    from websockets.frames import Close

    closed = ConnectionClosed(Close(rcvd, "") if rcvd else None,
                              Close(sent, "") if sent else None, rcvd_then_sent)
    assert gateway_client._closed_code(closed) == expected
