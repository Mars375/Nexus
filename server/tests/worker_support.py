"""Support for the tests of the chat worker (plan lot 2 PR 3d): a scripted Hermes behind the
in-process `FakeGateway`, and helpers to seed an admitted turn and drive a waiter.

`Sim` answers the calls of the allow-list the waiter makes: `runtime.describe`,
`session.resume`, `prompt.receipt` (its `receipts` list is replayed in order, the last one
repeating), `session.transcript` (pages of `limit` rows, the cursor being the index of the next
row) and `session.detach`. `hooks[method]` runs first and may answer itself (it returns True)
or only observe. Nothing is a real Hermes; markers and tickets are built at run time.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

from chats_support import new_thread, scalar, seed_out, thread_id
from gateway_support import HOME, FakeGateway, ticket
from sqlalchemy import text

from nexus.chats.link import Clock, Db, Env
from nexus.chats.waiter import Waiter

SID = "20261208_101500_a1b2c3"
AID = "adm-1"
BODY = "bonjour Helios"


def user_row(row_id: int, body: str = BODY, **extra) -> dict:
    return {"row_kind": "message", "role": "user", "row_id": row_id, "text": body,
            "display_kind": None} | extra


def assistant_row(row_id: int, body: str, **extra) -> dict:
    return {"row_kind": "message", "role": "assistant", "row_id": row_id, "text": body,
            "display_kind": None} | extra


class Sim:
    def __init__(self) -> None:
        self.sessions: dict[str, list[dict]] = {}
        self.lives: dict[str, str] = {}
        self.receipts: list[dict] = [{"status": "terminal", "outcome": "completed"}]
        self.polls = 0
        self.resumes = 0
        self.transcripts = 0
        self.hooks: dict = {}
        self.refuse: dict[str, str | None] = {}  # method -> reason; popped once used
        self.created: dict[str, str] = {}  # request_id -> stored id (one session per key)
        self.creates: list[dict] = []
        self.submits: list[dict] = []
        self.admission: dict = {"admission_id": AID, "status": "queued"}
        self.interrupts: list[dict] = []  # the params of each `session.interrupt`
        self.resolves: list[dict] = []  # the params of each `prompt.resolve_unknown`
        self.resolution: dict = {"status": "terminal", "outcome": "completed"}
        # The receipts that replace `receipts` once the call is made (None: unchanged).
        self.after_interrupt: list[dict] | None = None
        self.after_resolve: list[dict] | None = None
        # The session of the last `prompt.receipt` of each connection: a frame with effect must
        # aim at it. One aimed elsewhere is refused and listed in `misaimed`, not in `interrupts`.
        self.receipt_sessions: dict[int, str] = {}
        self.misaimed: list[str] = []

    async def respond(self, ws, frame: dict) -> None:
        method = frame["method"]
        hook = self.hooks.get(method)
        if hook is not None and await hook(ws, frame):
            return
        if method in self.refuse:
            reason = self.refuse.pop(method)
            await self._send(ws, frame, error={"code": -32000, "message": "refused",
                                               "data": {"reason": reason}})
        elif method == "runtime.describe":
            await self._send(ws, frame, result={
                "profile_id": HOME, "instance_id": "inst-1",
                "capabilities": ["durable-admission-v1", "session-transcript-v1"],
                "session_create": {"sources": ["tui"], "parameters": ["request_id"]}})
        elif method == "session.create":
            params = frame["params"]
            self.creates.append(params)
            stored = self.created.setdefault(
                params["request_id"], f"20261208_101500_{uuid.uuid4().hex[:6]}")
            self.sessions.setdefault(stored, [])
            live = f"live-{uuid.uuid4().hex[:8]}"
            self.lives[live] = stored
            await self._send(ws, frame, result={
                "session_id": live, "stored_session_id": stored, "subscription_id": "sub-1"})
        elif method == "prompt.submit":
            self.submits.append(frame["params"])
            await self._send(ws, frame, result=self.admission)
        elif method == "session.resume":
            stored = frame["params"]["session_id"]
            self.resumes += 1
            live = f"live-{uuid.uuid4().hex[:8]}"
            self.lives[live] = stored
            await self._send(ws, frame, result={
                "session_id": live, "stored_session_id": stored, "subscription_id": "sub-1"})
        elif method == "prompt.receipt":
            self.receipt_sessions[id(ws)] = frame["params"]["session_id"]
            index = min(self.polls, len(self.receipts) - 1)
            self.polls += 1
            await self._send(ws, frame, result={"admission_id": AID} | self.receipts[index])
        elif method == "session.transcript":
            self.transcripts += 1
            await self._send(ws, frame, result=self._page(frame["params"]))
        elif method in ("session.interrupt", "prompt.resolve_unknown") and (
                frame["params"]["session_id"] != self.receipt_sessions.get(id(ws))):
            self.misaimed.append(method)
            await self._send(ws, frame, error={"code": -32000, "message": "refused",
                                               "data": {"reason": "unknown_session"}})
        elif method == "session.interrupt":
            self.interrupts.append(frame["params"])
            self._replay(self.after_interrupt)
            await self._send(ws, frame, result={"execution_state": "idle"})
        elif method == "prompt.resolve_unknown":
            self.resolves.append(frame["params"])
            self._replay(self.after_resolve)
            await self._send(ws, frame, result={"admission_id": AID} | self.resolution)
        else:  # session.detach
            await self._send(ws, frame, result={})

    def _replay(self, receipts: list[dict] | None) -> None:
        if receipts is not None:
            self.receipts, self.polls = receipts, 0

    def _page(self, params: dict) -> dict:
        rows = self.sessions[self.lives[params["session_id"]]]
        start = int(params.get("cursor") or 0)
        page = rows[start:start + params["limit"]]
        return {"rows": page, "next_cursor": str(start + len(page)), "reset": False}

    @staticmethod
    async def _send(ws, frame: dict, **body) -> None:
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": frame["id"]} | body))

    @staticmethod
    async def ask(ws, method: str) -> None:
        """A question of the server (a request with an id): the client must answer -32601."""
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": f"q-{uuid.uuid4().hex[:6]}",
                                  "method": method, "params": {}}))


class FakeClock(Clock):
    """`now` is set by the test; sleeping really waits a little (the sockets are real)."""

    def __init__(self, at: datetime) -> None:
        self.at = at.astimezone(UTC)

    def now(self) -> datetime:
        return self.at

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(min(seconds, 0.01))


def seed_wait(client, sim: Sim, *, state: str = "admitted", body: str = BODY,
              ago: float = 0.0, replies: tuple[str, ...] = ("réponse",),
              before: tuple[dict, ...] = (), cursor_set: bool = True, at: datetime | None = None,
              sid: str = SID, code: str | None = None) -> tuple[str, int]:
    """A thread with a Hermes session holding `before`, our user row and `replies`, and an
    outgoing message in `state` (admitted `ago` seconds ago, or at the instant `at`), with `code`
    when it is `unknown`."""
    from nexus.clock import now

    chat = new_thread(client)
    rows = list(before) + [user_row(len(before) + 1, body)]
    rows += [assistant_row(len(rows) + 1 + i, reply) for i, reply in enumerate(replies)]
    sim.sessions[sid] = rows
    admitted = at or now() - timedelta(seconds=ago)
    extra = {"admission_id": AID, "admitted_at": admitted, "submitted_at": admitted}
    mid = seed_out(client, chat, state, body=body, code=code, **extra)
    cursor = str(len(before)) if cursor_set else None
    with client.app.state.sessionmaker.begin() as session:
        session.execute(text(
            "UPDATE chat_threads SET hermes_session_id = :sid, hermes_profile = 'default', "
            "transcript_cursor = :cursor WHERE id = :id"),
            {"sid": sid, "cursor": cursor, "id": thread_id(chat)})
    return chat, mid


class Rig:
    """A fake gateway, a scripted Hermes and the `attach` that points at them."""

    def __init__(self, client, settings, sim: Sim, **gateway_args) -> None:
        self.client, self.settings, self.sim = client, settings, sim
        self.ticket = ticket()
        self.attaches: list[float] = []
        self.attach_errors: list = []  # raised in turn by `attach` before it works
        self.gateway = FakeGateway(sim.respond, **gateway_args)
        self.db = Db(client.app.state.sessionmaker)

    async def __aenter__(self) -> Rig:
        await self.gateway.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.gateway.__aexit__(*exc)

    def attach(self, _settings):
        import time

        self.attaches.append(time.monotonic())
        if self.attach_errors:
            item = self.attach_errors.pop(0)
            if isinstance(item, BaseException):
                raise item
            item()  # a hook run before an attach that works
        return self.gateway.attach(self.ticket)

    def env(self, clock: Clock | None = None) -> Env:
        return Env(self.db, self.settings, self.attach, clock or Clock())

    def methods(self) -> list[str]:
        return self.gateway.sent_methods()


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


def expire_after(sim, clock, polls=2):
    async def scenario(_rig, _task):
        while sim.polls < polls:
            await asyncio.sleep(0.01)
        clock.at = START + timedelta(minutes=2)
    return scenario
