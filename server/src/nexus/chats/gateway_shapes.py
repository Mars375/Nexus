"""Envelopes and shapes of the gateway calls for the native chat (plan lot 2 PR 3, G9).

Each envelope builds its parameters with fixed keys (nothing else ever reaches a frame: no
`model`, `provider`, `toolsets`, `cwd`, truncation or confirmation flag) and checks the result
against the contract read in Hermes v0.23.2 (to confirm at the real reading). A shape off the
contract is `GatewayError("gateway_protocol")` unless a narrower code is named; no received
value is ever put in an exception. Ids of sessions, admissions and subscriptions are kept in
memory for the call that needs them, out of every `repr` (G27: never logged).

`interrupt` and `resolve_unknown` (PR 4, H9) send exactly the keys Hermes accepts and nothing else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib.metadata import version

from nexus.chats.gateway_cli import GatewayError, default_profile
from nexus.chats.gateway_client import RpcRefused

SOURCE = "tui"
CAPABILITIES = ("durable-admission-v1", "session-transcript-v1")
STATUSES = frozenset({"queued", "started", "unknown", "terminal"})
EXECUTION_STATES = frozenset({"idle", "running", "waiting", "unknown", "terminal"})
STORED_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")  # P7 of lot 1
ADMISSION_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
LIVE_ID_MAX = 256  # a live session id or a subscription id, kept in memory only
CURSOR_MAX = 512
PAGE_LIMIT = 200


@dataclass(frozen=True)
class Described:
    sends_client: bool  # `session.create` lists `client`: Nexus names itself


@dataclass(frozen=True)
class Opened:
    live_id: str = field(repr=False)
    stored_id: str = field(repr=False)
    subscription_id: str = field(repr=False)


@dataclass(frozen=True)
class Admission:
    admission_id: str = field(repr=False)
    status: str
    outcome: str | None


class _NoAdmission:
    """`prompt.submit` answered without a usable admission (`voice_stopped`, id missing or
    malformed): the frame left, nothing proves what became of it."""

    def __repr__(self) -> str:
        return "NoAdmission"


NoAdmission = _NoAdmission()


@dataclass(frozen=True)
class Receipt:
    status: str
    outcome: str | None
    execution_generation: int | None


@dataclass(frozen=True)
class Handle:
    """What `session.interrupt` says of the session once interrupted."""

    execution_state: str


@dataclass(frozen=True)
class Page:
    rows: tuple = field(repr=False)  # kept as received for the attribution (3c), never logged
    next_cursor: str | None = field(repr=False)
    reset: bool


def _fail(code: str = "gateway_protocol") -> GatewayError:
    return GatewayError(code)


def _text(value: object, longest: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= longest


def _names(value: object) -> frozenset[str]:
    """A list of texts as a set; anything else as the empty set (never a substring test)."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return frozenset()
    return frozenset(value)


def _dict(result: object) -> dict:
    if not isinstance(result, dict):
        raise _fail()
    return result


async def describe(conn, profile_id: str) -> Described:
    """`runtime.describe`: the contract of `session.create` and the profile served, which must
    be the one of the `attach` of this connection (G5)."""
    result = _dict(await conn.call("runtime.describe", {}))
    create = result.get("session_create")
    create = create if isinstance(create, dict) else {}
    sources, parameters = _names(create.get("sources")), _names(create.get("parameters"))
    capabilities = _names(result.get("capabilities"))
    if (SOURCE not in sources or "request_id" not in parameters
            or not capabilities.issuperset(CAPABILITIES)):
        raise _fail("gateway_incompatible")
    served = result.get("profile_id")
    if not (isinstance(served, str) and served == profile_id and default_profile(served)):
        raise _fail("gateway_profile")
    return Described(sends_client="client" in parameters)


def create_params(thread_id: int, described: Described) -> dict:
    if type(thread_id) is not int or thread_id < 1:
        raise ValueError("discussion invalide")
    params: dict = {"request_id": f"nexus-nx-chat-{thread_id}", "source": SOURCE}
    if described.sends_client:
        params["client"] = {"name": "nexus", "version": version("nexus")}
    return params


async def create(conn, thread_id: int, described: Described) -> Opened:
    """`session.create` under the key of the thread (G22: the same key on a retry)."""
    return _opened(await conn.call("session.create", create_params(thread_id, described)),
                   None)


async def resume(conn, stored_id: str) -> Opened:
    """`session.resume` by the stored id, without the history (4 MiB a frame). A refusal, or
    another session than the one asked, is `gateway_session_id`."""
    refused = False
    try:
        result = await conn.call("session.resume", {"session_id": stored_id,
                                                    "omit_messages": True})
    except RpcRefused:
        refused = True
    if refused:
        raise _fail("gateway_session_id")
    return _opened(result, stored_id)


def _opened(result: object, expected: str | None) -> Opened:
    result = _dict(result)
    live, subscription = result.get("session_id"), result.get("subscription_id")
    stored = result.get("stored_session_id")
    if not (_text(live, LIVE_ID_MAX) and _text(subscription, LIVE_ID_MAX)):
        raise _fail()
    if not isinstance(stored, str) or not STORED_ID.fullmatch(stored):
        raise _fail("gateway_session_id")
    if expected is not None and stored != expected:
        raise _fail("gateway_session_id")
    return Opened(live_id=live, stored_id=stored, subscription_id=subscription)


def submit_params(live_id: str, text: str, message_id: int) -> dict:
    if type(message_id) is not int or message_id < 1:
        raise ValueError("message invalide")
    return {"session_id": live_id, "text": text,
            "submission_id": f"nexus-nx-chatmsg-{message_id}"}


async def submit(conn, live_id: str, text: str, message_id: int) -> Admission | _NoAdmission:
    """`prompt.submit`; a refusal is left to the caller (`RpcRefused`, G18)."""
    result = await conn.call("prompt.submit", submit_params(live_id, text, message_id))
    if not isinstance(result, dict):
        return NoAdmission
    admission, status = result.get("admission_id"), result.get("status")
    outcome = result.get("outcome")
    if not (isinstance(admission, str) and ADMISSION_ID.fullmatch(admission)
            and isinstance(status, str) and status in STATUSES
            and (outcome is None or isinstance(outcome, str))):
        return NoAdmission
    return Admission(admission_id=admission, status=status, outcome=outcome)


def _receipt(result: object) -> Receipt:
    result = _dict(result)
    status, outcome = result.get("status"), result.get("outcome")
    generation = result.get("execution_generation")
    if not (isinstance(status, str) and status in STATUSES):
        raise _fail()
    if outcome is not None and not isinstance(outcome, str):
        raise _fail()
    if generation is not None and type(generation) is not int:
        raise _fail()
    return Receipt(status=status, outcome=outcome, execution_generation=generation)


async def receipt(conn, live_id: str, admission_id: str) -> Receipt:
    return _receipt(await conn.call("prompt.receipt", {
        "session_id": live_id, "admission_id": admission_id, "include_result": False}))


def _generation(value: object) -> int:
    if type(value) is not int:  # `bool` is an `int`: `True` is not a generation
        raise ValueError("génération invalide")
    return value


async def interrupt(conn, live_id: str, generation: int) -> Handle:
    """`session.interrupt` for the turn of this generation only; a refusal (`stale_generation`
    among them) is left to the caller."""
    params = {"session_id": live_id, "execution_generation": _generation(generation)}
    state = _dict(await conn.call("session.interrupt", params)).get("execution_state")
    if not (isinstance(state, str) and state in EXECUTION_STATES):
        raise _fail()
    return Handle(execution_state=state)


async def resolve_unknown(conn, live_id: str, admission_id: str, generation: int) -> Receipt:
    """`prompt.resolve_unknown`: Hermes refuses any other key; a refusal is left to the caller."""
    if not (isinstance(admission_id, str) and ADMISSION_ID.fullmatch(admission_id)):
        raise ValueError("admission invalide")
    return _receipt(await conn.call("prompt.resolve_unknown", {
        "session_id": live_id, "admission_id": admission_id,
        "execution_generation": _generation(generation)}))


def transcript_params(live_id: str, cursor: str | None) -> dict:
    params: dict = {"session_id": live_id, "limit": PAGE_LIMIT, "order": "oldest"}
    if cursor is not None:
        params["cursor"] = cursor
    return params


async def transcript(conn, live_id: str, cursor: str | None) -> Page:
    """One page, oldest first, from `cursor`; a refusal is left to the caller (G23)."""
    result = _dict(await conn.call("session.transcript", transcript_params(live_id, cursor)))
    rows, next_cursor = result.get("rows"), result.get("next_cursor")
    reset = result.get("reset")
    if not isinstance(rows, list) or not isinstance(reset, bool):
        raise _fail()
    if next_cursor is not None and not _text(next_cursor, CURSOR_MAX):
        raise _fail()
    return Page(rows=tuple(rows), next_cursor=next_cursor, reset=reset)


async def detach(conn, live_id: str, subscription_id: str) -> None:
    await conn.call("session.detach", {"session_id": live_id,
                                       "subscription_id": subscription_id})
