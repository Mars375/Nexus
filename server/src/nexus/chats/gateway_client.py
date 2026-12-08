"""WebSocket client of the Hermes gateway for the native chat (plan lot 2 PR 3, G7, G8).

One connection per `attach` (a ticket serves once). Nexus sends only the nine methods of
`ALLOWED`, checked before any frame is built; anything else is a programming error
(`ForbiddenMethod`), never a frame. A question of the server (a request with an `id`) gets the
JSON-RPC error `-32601`, never a result; an event is dropped, neither kept nor logged.

The ticket travels in the subprotocols of the handshake. `websockets` logs the handshake
headers and every frame at DEBUG, so the connection writes to `WS_LOG`, a logger that drops
everything whatever the level of the root. No proxy, no `Origin`, no redirect (a `Location`
could name another host, and the ticket would follow). Every failure is
`GatewayError(code)` raised outside any `except` block, so no exception of `websockets` (some
carry headers or frames) is ever reachable from it; a refusal is `RpcRefused(reason)`, where
`reason` is a short token of Hermes or `None`, its `message` and `detail` never kept.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import (
    ConnectionClosed,
    InvalidMessage,
    InvalidStatus,
    WebSocketException,
)

from nexus.chats.gateway_cli import PROTOCOL, Attach, GatewayError

ALLOWED = frozenset({
    "runtime.describe", "session.create", "session.resume", "session.detach", "prompt.submit",
    "prompt.receipt", "session.transcript", "session.interrupt", "prompt.resolve_unknown",
})
OPEN_SECONDS = 10.0
CALL_SECONDS = 15.0
SUBMIT_SECONDS = 30.0  # the answer of `prompt.submit` (G18)
CLOSE_SECONDS = 2.0  # a peer that never answers our close frame does not hold us longer
FRAME_MAX = 4 * 1024 * 1024
ID_MAX = 256  # the length of a text `id` of a server question we answer
METHOD_NOT_FOUND = -32601
REASON = re.compile(r"[a-z_]{1,40}")
# Close codes we send when the peer breaks the protocol (1009: a frame over `FRAME_MAX`).
PROTOCOL_CLOSES = frozenset({1002, 1003, 1007, 1009})

WS_LOG = logging.getLogger("nexus.chats.ws")
WS_LOG.setLevel(logging.CRITICAL + 1)
WS_LOG.propagate = False
WS_LOG.addHandler(logging.NullHandler())


class ForbiddenMethod(AssertionError):
    """A method off `ALLOWED`: a programming error, never a frame."""


class RpcRefused(Exception):
    """Hermes refused a call; `reason` is its short code when it follows `REASON`, else None."""

    def __init__(self, reason: str | None) -> None:
        super().__init__(reason)
        self.reason = reason


class _Direct(ws_connect):
    """`connect` that follows no redirect: the error stays the refusal it is."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


async def connect(attach: Attach) -> Connection:
    """Open the connection of one `attach`; `GatewayError` with a fixed code otherwise."""
    code = None
    try:
        ws = await _Direct(
            attach.url, subprotocols=list(attach.protocols), proxy=None, max_size=FRAME_MAX,
            open_timeout=OPEN_SECONDS, close_timeout=CLOSE_SECONDS, logger=WS_LOG)
    except TimeoutError:  # before OSError: it is one
        code = "gateway_timeout"
    except (InvalidStatus, InvalidMessage, OSError):
        code = "gateway_down"
    except WebSocketException:  # a subprotocol we did not offer, a malformed handshake
        code = "gateway_protocol"
    if code is not None:
        raise GatewayError(code)
    if ws.subprotocol != PROTOCOL:
        await ws.close()
        raise GatewayError("gateway_protocol")
    return Connection(ws)


class Connection:
    """One open connection: calls one at a time, ids increasing from 1."""

    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._last_id = 0
        self.refused_questions = 0

    def __repr__(self) -> str:
        return "<connexion à la passerelle>"

    async def __aenter__(self) -> Connection:
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.close()

    async def close(self) -> None:
        await self._ws.close()  # bounded by `CLOSE_SECONDS`, then the transport is aborted

    async def call(self, method: str, params: dict) -> object:
        """The `result` of `method`; `RpcRefused` on an `error`; `GatewayError` when the
        connection fails, breaks the protocol or exceeds the delay (then it is closed)."""
        if method not in ALLOWED:
            raise ForbiddenMethod("méthode hors de la liste blanche")
        self._last_id += 1
        ident = self._last_id
        frame = json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params},
                           ensure_ascii=False, allow_nan=False)
        seconds = SUBMIT_SECONDS if method == "prompt.submit" else CALL_SECONDS
        code, answer = None, None
        try:
            async with asyncio.timeout(seconds):  # one deadline for the whole exchange
                await self._ws.send(frame)
                answer = await self._receive(ident)
        except TimeoutError:
            code = "gateway_timeout"
        except ConnectionClosed as closed:
            code = _closed_code(closed)
        if code is None and answer is None:
            code = "gateway_protocol"
        if code is not None:
            await self.close()
            raise GatewayError(code)
        kind, value = answer
        if kind == "error":
            raise RpcRefused(value)
        return value

    async def idle(self, seconds: float) -> None:
        """Read and handle the frames for `seconds` (between two receipts): questions are
        refused, events dropped, a stray answer ignored."""
        code = None
        try:
            async with asyncio.timeout(seconds):
                await self._receive(None)
        except TimeoutError:
            pass  # the wait is over
        except ConnectionClosed as closed:
            code = _closed_code(closed)
        else:
            code = "gateway_protocol"  # `_receive` only returns on a broken frame here
        if code is not None:
            await self.close()
            raise GatewayError(code)

    async def _receive(self, ident: int | None) -> tuple[str, object] | None:
        """The answer to `ident` as `("result", value)` or `("error", reason)`; `None` on a
        frame that breaks the protocol. With `ident=None`, runs until cancelled or broken."""
        while True:
            message = _decode(await self._ws.recv())
            if message is None:
                return None
            if "method" in message:
                if not await self._question(message):
                    return None
                continue
            found = message.get("id")
            if ident is None or type(found) is not int or found != ident:
                continue  # an answer to nothing we wait for (`True == 1`: hence the type)
            return _answer(message)

    async def _question(self, message: dict) -> bool:
        """Refuse a question of the server (`-32601`), drop an event; False on a bad id."""
        ident = message.get("id")
        if ident is None:
            return True  # an event: neither kept nor logged
        if not (type(ident) is int or (isinstance(ident, str) and len(ident) <= ID_MAX)):
            return False
        self.refused_questions += 1
        await self._ws.send(json.dumps({
            "jsonrpc": "2.0", "id": ident,
            "error": {"code": METHOD_NOT_FOUND, "message": "method not found"}}))
        return True


def _refuse_constant(_name: str) -> None:
    raise ValueError("constante refusée")


def _decode(raw: object) -> dict | None:
    """A text frame holding one JSON object (no `NaN`), else None."""
    if not isinstance(raw, str):
        return None
    try:
        message = json.loads(raw, parse_constant=_refuse_constant)
    except (ValueError, RecursionError):
        message = None
    return message if isinstance(message, dict) else None


def _answer(message: dict) -> tuple[str, object] | None:
    if message.get("jsonrpc") != "2.0" or ("result" in message) == ("error" in message):
        return None
    if "result" in message:
        return "result", message["result"]
    error = message["error"]
    data = error.get("data") if isinstance(error, dict) else None
    reason = data.get("reason") if isinstance(data, dict) else None
    return "error", reason if isinstance(reason, str) and REASON.fullmatch(reason) else None


def _closed_code(closed: ConnectionClosed) -> str:
    """`gateway_protocol` when we closed on a broken frame (too big, not UTF-8), otherwise
    `gateway_down` (the peer left, the keepalive failed)."""
    sent = closed.sent
    ours = sent is not None and closed.rcvd_then_sent is not True  # not an echo of the peer's
    return "gateway_protocol" if ours and sent.code in PROTOCOL_CLOSES else "gateway_down"
