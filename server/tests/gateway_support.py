"""Support for the chat gateway tests (plan lot 2 PR 3a, 3b): a fake `hermes gateway attach
--json` and an in-process gateway (`FakeGateway`, `RawServer`).

No test ever runs the real `hermes`: the fake is named `fake-gateway-cli` (the guard of
`conftest.never_the_real_codex` refuses a `hermes` stem). It replays `scenario.json` (a list of
answers consumed in order, the last one repeating) and logs every call to `calls.jsonl`: argv,
the names of its environment variables and a few values. It starts no process of its own.
Tickets and markers are built at run time.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import socket
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from nexus.chats import gateway_cli

PROTOCOL = "hermes-gateway-v1"
URL = "ws://127.0.0.1:47011/api/ws"
SHA = "c0de5ha1"
HOME = r"C:\Users\loic\AppData\Local\hermes"

FAKE_SCRIPT = r'''
import json, os, sys, time
from pathlib import Path

here = Path(__file__).parent
state_file = here / "state.json"
count = int(state_file.read_text()) if state_file.exists() else 0
state_file.write_text(str(count + 1))
with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({
        "argv": sys.argv[1:], "env": sorted(os.environ),
        "utf8": os.environ.get("PYTHONUTF8"), "io": os.environ.get("PYTHONIOENCODING"),
        "home": os.environ.get("HERMES_HOME"), "pid": os.getpid(),
    }) + "\n")
if sys.argv[1:] != ["gateway", "attach", "--json"]:
    sys.exit(2)  # nothing else is ever served, `--start` and `--recover` least of all
answers = json.loads((here / "scenario.json").read_text(encoding="utf-8"))
answer = answers[min(count, len(answers) - 1)]
if answer.get("child"):  # a descendant that holds stdout, off any console, same group
    import subprocess
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; [time.sleep(0.05) for _ in range(1200)]"],
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    (here / "child.tmp").write_text(str(child.pid))
    os.replace(here / "child.tmp", here / "child.pid")
if answer.get("flood"):  # stdout without end (bounded)
    end = time.monotonic() + 60
    while time.monotonic() < end:
        try:
            sys.stdout.buffer.write(b"x" * 65536)
            sys.stdout.buffer.flush()
        except OSError:
            sys.exit(1)
if answer.get("hold"):  # wait for the test to release it (bounded)
    release = here / "release"
    end = time.monotonic() + 30
    while not release.exists() and time.monotonic() < end:
        time.sleep(0.02)
if answer.get("hang"):
    end = time.monotonic() + 60
    while time.monotonic() < end:
        time.sleep(0.05)
out = answer.get("stdout", "")
sys.stdout.buffer.write(out.encode("utf-8"))
sys.stdout.buffer.flush()
sys.stderr.buffer.write(answer.get("stderr", "").encode("utf-8"))
sys.exit(answer.get("exit", 0))
'''


def make_fake_gateway(folder: Path, *answers: dict) -> Path:
    """A launcher for the fake `attach` in `folder`, replaying `answers`."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_gateway.py"
    script.write_text(FAKE_SCRIPT, encoding="utf-8")
    set_answers(folder, *answers)
    if sys.platform == "win32":
        launcher = folder / "fake-gateway-cli.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = folder / "fake-gateway-cli"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    return launcher


def set_answers(folder: Path, *answers: dict) -> None:
    (folder / "scenario.json").write_text(json.dumps(list(answers) or [answer()]),
                                         encoding="utf-8")
    for name in ("state.json", "release", "child.pid"):
        stale = folder / name
        if stale.exists():
            stale.unlink()


def release(binary: Path) -> None:
    (binary.parent / "release").write_text("go", encoding="utf-8")


def calls(binary: Path) -> list[dict]:
    log = binary.parent / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def ticket() -> str:
    return "tk" + secrets.token_hex(16)


def payload(ticket_value: str, **changes) -> dict:
    """A successful `attach --json`, shaped like the reading of 2026-12-07 (cadrage §0): the
    ticket travels in `protocols` too. `changes` replaces top-level keys; `endpoint` entries
    are merged."""
    extra = changes.pop("endpoint", {})
    endpoint = {
        "api_origin": "http://127.0.0.1:47011", "authority_epoch": 3,
        "capabilities": ["durable-admission-v1"], "code_sha": SHA, "control_home": HOME,
        "instance_id": "inst-1", "profile_id": HOME, "runtime_protocol": PROTOCOL,
        "supervisor": "none",
    }
    endpoint = endpoint | extra if isinstance(extra, dict) else extra
    return {
        "state": "ready", "supervisor": "none", "client_code_sha": SHA, "detail": "attached",
        "endpoint": endpoint, "protocol": PROTOCOL, "protocols": [PROTOCOL, ticket_value],
        "reason_code": None, "start_context": None, "url": URL, "ticket": ticket_value,
    } | changes


def answer(stdout: dict | str | None = None, *, exit: int = 0, stderr: str = "",
           hang: bool = False, hold: bool = False, child: bool = False,
           flood: bool = False) -> dict:
    out = "" if stdout is None else stdout if isinstance(stdout, str) else json.dumps(stdout)
    return {"stdout": out, "exit": exit, "stderr": stderr, "hang": hang, "hold": hold,
            "child": child, "flood": flood}


def child_pid(binary: Path) -> int | None:
    """The pid of the descendant an answer with `child=True` started, once written."""
    try:
        return int((binary.parent / "child.pid").read_text())
    except (OSError, ValueError):
        return None


def kill_pid(pid: int) -> None:
    """Cleanup after a failed assertion: never leave the descendant running."""
    import os
    import signal
    import subprocess

    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def ready(ticket_value: str, **changes) -> dict:
    return answer(payload(ticket_value, **changes))


# --- PR 3b: an in-process gateway (`hermes-gateway-v1` over WebSocket) -------------------

# The fake gateway logs nothing either: `websockets` copies the handshake headers (the ticket)
# and every frame into its DEBUG lines, on the server side too.
QUIET = logging.getLogger("tests.fake_gateway")
QUIET.setLevel(logging.CRITICAL + 1)
QUIET.propagate = False
QUIET.addHandler(logging.NullHandler())

Responder = Callable[[Any, dict], Awaitable[None]]


async def answer_empty(ws, frame: dict) -> None:
    """The default behaviour: an empty result to every call."""
    await ws.send(json.dumps({"jsonrpc": "2.0", "id": frame["id"], "result": {}}))


class FakeGateway:
    """A `hermes-gateway-v1` server on 127.0.0.1, in the loop of the test.

    `respond(ws, frame)` is awaited for each frame of the client that carries a `method`;
    `choose` is the subprotocol it selects (`"ticket"` selects the ticket itself, `None`
    none); `status` refuses the handshake with that HTTP status. It records the frames it
    receives (`frames`), the handshake headers (`handshakes`) and its connections.
    """

    def __init__(self, respond: Responder = answer_empty, *, choose: str | None = PROTOCOL,
                 status: int | None = None, location: str | None = None) -> None:
        self.respond = respond
        self.choose = choose
        self.status = status
        self.location = location
        self.frames: list[dict] = []
        self.handshakes: list[dict[str, list[str]]] = []
        self.paths: list[str] = []
        self.connections = 0
        self.closed = 0
        self.live: set = set()
        self.port = 0

    async def __aenter__(self) -> FakeGateway:
        self.server = await serve(
            self._handle, "127.0.0.1", 0, select_subprotocol=self._select,
            process_request=self._process, logger=QUIET, max_size=None)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc) -> None:
        self.server.close()
        await self.server.wait_closed()

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/api/ws"

    def attach(self, ticket_value: str) -> gateway_cli.Attach:
        return gateway_cli.Attach(url=self.url, protocols=(PROTOCOL, ticket_value),
                                  profile_id=HOME)

    def _select(self, _connection, offered):
        if self.choose == "ticket":
            return offered[-1]
        return self.choose

    def _process(self, _connection, request):
        headers: dict[str, list[str]] = {}
        for name, value in request.headers.raw_items():
            headers.setdefault(name.lower(), []).append(value)
        self.handshakes.append(headers)
        self.paths.append(request.path)
        if self.status is not None:
            response = _connection.respond(self.status, "refused\n")
            if self.location is not None:
                response.headers["Location"] = self.location
            return response
        return None

    async def _handle(self, ws) -> None:
        self.connections += 1
        self.live.add(ws)
        try:
            async for raw in ws:
                frame = json.loads(raw)
                self.frames.append(frame)
                if "method" in frame:
                    await self.respond(ws, frame)
        except ConnectionClosed:
            pass
        finally:
            self.live.discard(ws)
            self.closed += 1

    async def close_all(self) -> None:
        """Cut every open connection from the gateway's side."""
        for ws in list(self.live):
            await ws.close()

    def sent_methods(self) -> list[str]:
        return [frame["method"] for frame in self.frames if "method" in frame]


class RawServer:
    """A bare TCP server on 127.0.0.1 for what `websockets` would not do: a handshake that
    never answers, a close frame never acknowledged. `behave(reader, writer)` serves each
    connection; it must end when the client goes (`reader` at EOF)."""

    def __init__(self, behave: Callable[[asyncio.StreamReader, asyncio.StreamWriter],
                                        Awaitable[None]]) -> None:
        self.behave = behave
        self.connections = 0
        self.port = 0

    async def __aenter__(self) -> RawServer:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc) -> None:
        self.server.close()
        self.server.abort_clients()
        await self.server.wait_closed()

    def attach(self, ticket_value: str) -> gateway_cli.Attach:
        return gateway_cli.Attach(url=f"ws://127.0.0.1:{self.port}/api/ws",
                                  protocols=(PROTOCOL, ticket_value), profile_id=HOME)

    async def _handle(self, reader, writer) -> None:
        self.connections += 1
        try:
            await self.behave(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


async def never_answer(reader, _writer) -> None:
    """Accept the connection, read the handshake, answer nothing until the client leaves."""
    while await reader.read(4096):
        pass


async def accept_then_mute(reader, writer) -> None:
    """Complete the handshake, send one binary frame, then ignore every frame (the close
    frame of the client included) until it leaves."""
    head = await reader.readuntil(b"\r\n\r\n")
    key = next(line.split(b":", 1)[1].strip() for line in head.split(b"\r\n")
               if line.lower().startswith(b"sec-websocket-key:"))
    accept = base64.b64encode(hashlib.sha1(key + WS_GUID).digest())
    writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                 b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n"
                 b"Sec-WebSocket-Protocol: " + PROTOCOL.encode() + b"\r\n\r\n")
    writer.write(b"\x82\x02ok")  # a binary frame: the client must give up on it
    await writer.drain()
    while await reader.read(4096):
        pass


WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def closed_port() -> int:
    """A port of 127.0.0.1 nobody listens on (bound, then released)."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
