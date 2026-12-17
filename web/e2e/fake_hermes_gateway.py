"""The fake Hermes gateway of the chat e2e (spec lot 2 §10.13), started by Playwright.

Usage: `fake_hermes_gateway.py <folder> <port>`, run by the server's `uv` environment. It reuses
the fakes of the server tests: `gateway_support.FakeGateway` serves `hermes-gateway-v1` on
127.0.0.1:<port> (bound there only), with a scripted Helios built on `worker_support.Sim`; then
`gateway_support.make_fake_gateway` writes, in `folder`, the fake `hermes gateway attach --json`
that hands out this address and a ticket drawn now (any other sub-command exits 2, so Nexus never
registers it as an executor). The handshake must offer that ticket.

Each `prompt.submit` writes the user row with the exact text sent and, unless the text holds
« ATTENDRE », one fixed reply of Helios: the turn is over at the first receipt. A turn left
running ends on `session.interrupt` of its generation. Nothing is logged: the ticket travels in
the handshake.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

from gateway_support import (  # noqa: E402
    PROTOCOL,
    QUIET,
    FakeGateway,
    make_fake_gateway,
    ready,
    ticket,
)
from websockets.asyncio.server import serve  # noqa: E402
from worker_support import Sim, assistant_row, user_row  # noqa: E402

REPLY = "Réponse de Helios (fausse passerelle)."
HOLD = "ATTENDRE"


class Helios(Sim):
    """`Sim` with one admission per message: its rows, its receipt, its generation."""

    def __init__(self) -> None:
        super().__init__()
        self.turns: dict[str, dict] = {}  # admission id -> what its receipt says

    async def respond(self, ws, frame: dict) -> None:
        method, params = frame["method"], frame.get("params") or {}
        if method == "prompt.submit":
            await self._send(ws, frame, result=self._submit(params))
        elif method == "prompt.receipt":
            self.receipt_sessions[id(ws)] = params["session_id"]
            turn = self.turns.get(params["admission_id"], {"status": "unknown"})
            await self._send(ws, frame, result={"admission_id": params["admission_id"]} | turn)
        elif method == "session.interrupt":
            await self._interrupt(ws, frame, params["execution_generation"])
        else:  # describe, create, resume, transcript, detach: as the server tests have them
            await super().respond(ws, frame)

    def _submit(self, params: dict) -> dict:
        rows = self.sessions[self.lives[params["session_id"]]]
        text = params["text"]
        rows.append(user_row(len(rows) + 1, text))
        generation = len(self.turns) + 1
        admission = f"adm-{generation}"
        turn = {"status": "started", "outcome": None, "execution_generation": generation}
        if HOLD not in text:
            rows.append(assistant_row(len(rows) + 1, REPLY))
            turn |= {"status": "terminal", "outcome": "completed"}
        self.turns[admission] = turn
        return {"admission_id": admission, "status": "queued"}

    async def _interrupt(self, ws, frame: dict, generation: object) -> None:
        running = [t for t in self.turns.values()
                   if t["execution_generation"] == generation and t["status"] == "started"]
        if not running:
            await self._send(ws, frame, error={"code": -32000, "message": "refused",
                                               "data": {"reason": "stale_generation"}})
            return
        running[0] |= {"status": "terminal", "outcome": "interrupted"}
        await self._send(ws, frame, result={"execution_state": "idle"})


class Gateway(FakeGateway):
    """`FakeGateway` on a fixed port (Playwright waits for it), selecting the protocol only for
    a handshake that offers the ticket handed out."""

    def __init__(self, respond, port: int, ticket_value: str) -> None:
        super().__init__(respond)
        self.fixed, self.ticket = port, ticket_value

    async def __aenter__(self) -> Gateway:
        self.server = await serve(
            self._handle, "127.0.0.1", self.fixed, select_subprotocol=self._select,
            process_request=self._process, logger=QUIET, max_size=None)
        self.port = self.fixed
        return self

    def _select(self, _connection, offered):
        return PROTOCOL if PROTOCOL in offered and self.ticket in offered else None

    def _process(self, connection, request):
        """Refuse a handshake that does not offer the protocol and the ticket: the gateway
        itself closes the door, not only the client of Nexus."""
        offered = {
            item.strip()
            for value in request.headers.get_all("Sec-WebSocket-Protocol")
            for item in value.split(",")
        }
        if PROTOCOL not in offered or self.ticket not in offered:
            return connection.respond(403, "refused\n")
        return super()._process(connection, request)


async def main(folder: Path, port: int) -> None:
    value = ticket()
    # Written before the port is bound: when Playwright sees the port, the fake CLI exists.
    make_fake_gateway(folder, ready(value, url=f"ws://127.0.0.1:{port}/api/ws"))
    async with Gateway(Helios().respond, port, value):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), int(sys.argv[2])))
