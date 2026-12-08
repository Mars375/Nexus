"""Envelopes and shapes of the gateway calls (plan lot 2 PR 3b, G9; cases B12 to B18, and
the envelope half of B2).

`Stub` stands for a connection: it records `(method, params)` and replays canned results, so
these tests need no socket. Received values are built at run time.
"""

import asyncio
from importlib.metadata import version

import pytest
from chats_support import marker
from gateway_support import HOME

from nexus.chats import gateway_shapes as shapes
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gateway_client import ALLOWED, RpcRefused

STORED = "20261208_101500_a1b2c3"
NEVER_SENT = {"model", "provider", "toolsets", "title", "cwd", "api_key", "base_url", "yolo",
              "skills", "run_budget", "display_kind", "queued", "profile", "messages"}


class Stub:
    def __init__(self, *results):
        self.results = list(results)
        self.calls: list[tuple[str, dict]] = []

    async def call(self, method, params):
        assert method in ALLOWED
        self.calls.append((method, params))
        found = self.results.pop(0)
        if isinstance(found, BaseException):
            raise found
        return found


def run(scenario):
    return asyncio.run(scenario)


def code(scenario) -> str:
    with pytest.raises(GatewayError) as caught:
        run(scenario)
    error = caught.value
    assert error.__cause__ is None and error.__context__ is None
    return error.code


def described(**changes) -> dict:
    create = {"sources": ["cli", "tui"], "parameters": ["request_id", "source"]}
    given = changes.pop("session_create", {})
    create = create | given if isinstance(given, dict) else given
    return {"instance_id": "inst-1", "profile_id": HOME, "authority_epoch": 3,
            "capabilities": ["durable-admission-v1", "session-transcript-v1", "x"],
            "session_create": create} | changes


def snapshot(**changes) -> dict:
    return {"session_id": "live-1", "stored_session_id": STORED, "messages": [],
            "subscription_id": "sub-1", "running": False} | changes


# B12 --------------------------------------------------------------------------------------

def test_describe_accepts_the_contract():
    stub = Stub(described())
    assert run(shapes.describe(stub, HOME)) == shapes.Described(sends_client=False)
    assert stub.calls == [("runtime.describe", {})]
    found = run(shapes.describe(Stub(described(session_create={
        "parameters": ["request_id", "source", "client"]})), HOME))
    assert found.sends_client is True


@pytest.mark.parametrize("changes", [
    {"session_create": {"sources": ["cli"]}},
    {"session_create": {"sources": "xtuix"}},  # a text is never searched as a substring
    {"session_create": {"sources": [["tui"]]}},
    {"session_create": {"parameters": ["source"]}},
    {"session_create": {"parameters": "request_id"}},
    {"session_create": None},
    {"capabilities": ["durable-admission-v1"]},
    {"capabilities": ["session-transcript-v1"]},
    {"capabilities": "durable-admission-v1 session-transcript-v1"},
    {"capabilities": None},
])
def test_describe_rules(changes):
    assert code(shapes.describe(Stub(described(**changes)), HOME)) == "gateway_incompatible"


@pytest.mark.parametrize("served", [
    HOME + "\\profiles\\work", HOME.upper(), HOME + "\\", "work", "", None, 3, [HOME]])
def test_describe_profile_must_be_the_one_attached(served):
    found = code(shapes.describe(Stub(described(profile_id=served)), HOME))
    assert found == "gateway_profile"


def test_describe_refuses_a_profile_home_even_when_both_agree():
    work = HOME + "\\profiles\\work"
    assert code(shapes.describe(Stub(described(profile_id=work)), work)) == "gateway_profile"


@pytest.mark.parametrize("result", [None, [], "ok", 3])
def test_describe_needs_an_object(result):
    assert code(shapes.describe(Stub(result), HOME)) == "gateway_protocol"


# B13 --------------------------------------------------------------------------------------

def test_create_params_and_stored_id():
    stub = Stub(snapshot())
    opened = run(shapes.create(stub, 7, shapes.Described(sends_client=False)))
    assert stub.calls == [("session.create", {"request_id": "nexus-nx-chat-7", "source": "tui"})]
    assert opened == shapes.Opened(live_id="live-1", stored_id=STORED, subscription_id="sub-1")
    assert STORED not in repr(opened) and "live-1" not in repr(opened)
    stub = Stub(snapshot())
    run(shapes.create(stub, 7, shapes.Described(sends_client=True)))
    assert stub.calls[0][1] == {"request_id": "nexus-nx-chat-7", "source": "tui",
                                "client": {"name": "nexus", "version": version("nexus")}}


@pytest.mark.parametrize("stored", [STORED.upper(), "a" * 129, "../x", "", 3, None, "_x",
                                    "a b", "é"])
def test_create_refuses_a_stored_id_off_its_shape(stored):
    found = code(shapes.create(Stub(snapshot(stored_session_id=stored)), 7,
                               shapes.Described(sends_client=False)))
    assert found == "gateway_session_id"


@pytest.mark.parametrize("changes", [{"session_id": ""}, {"session_id": 3},
                                     {"subscription_id": None}, {"subscription_id": "s" * 257}])
def test_create_needs_live_ids(changes):
    found = code(shapes.create(Stub(snapshot(**changes)), 7,
                               shapes.Described(sends_client=False)))
    assert found == "gateway_protocol"


@pytest.mark.parametrize("thread_id", [0, -1, True, "7", 7.0])
def test_create_needs_a_thread_number(thread_id):
    with pytest.raises(ValueError):
        shapes.create_params(thread_id, shapes.Described(sends_client=False))


# B14 --------------------------------------------------------------------------------------

def test_resume_params():
    stub = Stub(snapshot(messages_omitted=True))
    opened = run(shapes.resume(stub, STORED))
    assert stub.calls == [("session.resume", {"session_id": STORED, "omit_messages": True})]
    assert opened.stored_id == STORED and opened.live_id == "live-1"


@pytest.mark.parametrize("answer", [RpcRefused("not_found"), RpcRefused(None),
                                    snapshot(stored_session_id="20261208_101500_ffffff")])
def test_resume_refused_or_elsewhere(answer):
    assert code(shapes.resume(Stub(answer), STORED)) == "gateway_session_id"


# B15 --------------------------------------------------------------------------------------

def admission(**changes) -> dict:
    return {"admission_id": "adm-1:2.x_y", "ref": {}, "sequence": 1, "status": "queued",
            "outcome": None, "authority_epoch": 3, "execution_generation": None} | changes


def test_submit_params_and_admission():
    stub = Stub(admission())
    found = run(shapes.submit(stub, "live-1", "Bonjour", 12))
    assert stub.calls == [("prompt.submit", {"session_id": "live-1", "text": "Bonjour",
                                             "submission_id": "nexus-nx-chatmsg-12"})]
    assert found == shapes.Admission(admission_id="adm-1:2.x_y", status="queued", outcome=None)
    assert "adm-1" not in repr(found)


@pytest.mark.parametrize("result", [
    {"voice_stopped": True}, admission(admission_id=None), {"status": "queued"},
    admission(admission_id="a b"), admission(admission_id="a" * 129),
    admission(admission_id=""), admission(status="done"), admission(status=["queued"]),
    admission(status=None), admission(outcome=3), None, [], "ok",
])
def test_submit_without_admission(result):
    assert run(shapes.submit(Stub(result), "live-1", "x", 12)) is shapes.NoAdmission


def test_submit_leaves_a_refusal_to_the_caller():
    with pytest.raises(RpcRefused):
        run(shapes.submit(Stub(RpcRefused("queue_full")), "live-1", "x", 12))


# B16 --------------------------------------------------------------------------------------

def test_receipt_shapes():
    stub = Stub(admission(status="terminal", outcome="completed", execution_generation=4))
    found = run(shapes.receipt(stub, "live-1", "adm-1"))
    assert stub.calls == [("prompt.receipt", {"session_id": "live-1", "admission_id": "adm-1",
                                              "include_result": False})]
    assert found == shapes.Receipt(status="terminal", outcome="completed",
                                   execution_generation=4)


@pytest.mark.parametrize("result", [
    admission(status="done"), admission(status=None), admission(status={"s": 1}),
    admission(outcome=3), admission(outcome=["completed"]),
    admission(execution_generation=True), admission(execution_generation="4"),
    admission(execution_generation=4.0), None, [],
])
def test_receipt_off_the_contract(result):
    assert code(shapes.receipt(Stub(result), "live-1", "adm-1")) == "gateway_protocol"


# B17 --------------------------------------------------------------------------------------

def page(**changes) -> dict:
    return {"session_id": "live-1", "rows": [{"row_id": 1}], "next_cursor": "c1",
            "reset": False} | changes


def test_transcript_page_shapes():
    stub = Stub(page(), page(rows=[], next_cursor="c" * 512, reset=True))
    first = run(shapes.transcript(stub, "live-1", None))
    second = run(shapes.transcript(stub, "live-1", "c1"))
    assert stub.calls == [
        ("session.transcript", {"session_id": "live-1", "limit": 200, "order": "oldest"}),
        ("session.transcript", {"session_id": "live-1", "limit": 200, "order": "oldest",
                                "cursor": "c1"}),
    ]
    assert first == shapes.Page(rows=({"row_id": 1},), next_cursor="c1", reset=False)
    assert second.reset is True and second.next_cursor == "c" * 512
    mark = marker()
    shown = repr(run(shapes.transcript(Stub(page(rows=[{"text": mark}])), "live-1", None)))
    assert mark not in shown


@pytest.mark.parametrize("changes", [
    {"next_cursor": "c" * 513}, {"next_cursor": ""}, {"next_cursor": 3},
    {"reset": "false"}, {"reset": 0}, {"reset": None},
    {"rows": "rows"}, {"rows": None}, {"rows": {"0": {}}},
])
def test_transcript_page_off_the_contract(changes):
    found = code(shapes.transcript(Stub(page(**changes)), "live-1", None))
    assert found == "gateway_protocol"


def test_transcript_without_reset_is_off_the_contract():
    result = page()
    del result["reset"]
    assert code(shapes.transcript(Stub(result), "live-1", None)) == "gateway_protocol"


def test_transcript_accepts_a_null_cursor_and_leaves_refusals_to_the_caller():
    assert run(shapes.transcript(Stub(page(next_cursor=None)), "live-1", "c1")).next_cursor is None
    with pytest.raises(RpcRefused):
        run(shapes.transcript(Stub(RpcRefused("not_found")), "live-1", None))


# B18 --------------------------------------------------------------------------------------

def test_detach_params():
    stub = Stub({})
    assert run(shapes.detach(stub, "live-1", "sub-1")) is None
    assert stub.calls == [("session.detach", {"session_id": "live-1",
                                              "subscription_id": "sub-1"})]


# B2, the envelope half --------------------------------------------------------------------

def test_envelopes_carry_exact_keys_only():
    stub = Stub(described(session_create={"parameters": ["request_id", "client"]}),
                snapshot(), snapshot(), admission(), admission(), page(), {})
    profile = run(shapes.describe(stub, HOME))
    run(shapes.create(stub, 1, profile))
    run(shapes.resume(stub, STORED))
    run(shapes.submit(stub, "live-1", "x", 1))
    run(shapes.receipt(stub, "live-1", "adm-1"))
    run(shapes.transcript(stub, "live-1", "c1"))
    run(shapes.detach(stub, "live-1", "sub-1"))
    keys = {method: set(params) for method, params in stub.calls}
    assert keys == {
        "runtime.describe": set(),
        "session.create": {"request_id", "source", "client"},
        "session.resume": {"session_id", "omit_messages"},
        "prompt.submit": {"session_id", "text", "submission_id"},
        "prompt.receipt": {"session_id", "admission_id", "include_result"},
        "session.transcript": {"session_id", "limit", "order", "cursor"},
        "session.detach": {"session_id", "subscription_id"},
    }
    for _method, params in stub.calls:
        assert not NEVER_SENT & set(params)
        assert not any(k.startswith(("truncate_", "confirm_")) for k in params)
