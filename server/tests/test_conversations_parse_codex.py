"""Extraction of Codex rollout lines (spec §3.2, §6.5; plan PR 3 §3.1, §5): what is kept, what is
skipped, and what never reaches `redact`. Every line is invented; secrets are built at runtime."""

import json
from datetime import timedelta

import pytest
from claude_sessions_support import NOW, ghp, marker
from codex_sessions_support import item, message, new_session, other, session_meta

from nexus.conversations import masking
from nexus.conversations.parse_codex import INJECTED, parse_line

OLD = NOW - timedelta(days=31)


def parse(line, *, first=False, not_before=OLD):
    data = line if isinstance(line, bytes) else json.dumps(line).encode()
    return parse_line(data, at_file_start=first, not_before=not_before)


@pytest.fixture
def redacts(monkeypatch):
    """Counts the calls to `redact` as `masking` reaches it (its own imported name)."""
    calls = []
    real = masking.redact

    def spy(text):
        calls.append(len(text))
        return real(text)

    monkeypatch.setattr(masking, "redact", spy)
    return calls


def test_a_user_and_an_assistant_message():
    user = parse(message(3, "user", ["bonjour"]))
    answer = parse(message(4, "assistant", ["salut"]))

    assert user.kind == answer.kind == "message"
    assert (user.message.author, user.message.external_id, user.message.body) == (
        "unknown", "3", "bonjour")
    assert (answer.message.author, answer.message.role, answer.message.model) == (
        "codex", "assistant", None)


@pytest.mark.parametrize("value", [None, 1, 1.5, True, [], ["x"], {}, {"a": 1}, ""])
@pytest.mark.parametrize("where", ["type", "payload", "payload.type", "role", "block",
                                   "text", "content", "ordinal", "timestamp"])
def test_non_text_json_values_never_raise(where, value):
    line = message(1, "user", ["texte"])
    if where in ("type", "ordinal", "timestamp", "payload"):
        line[where] = value
    elif where in ("payload.type", "role", "content"):
        line["payload"][where.removeprefix("payload.")] = value
    elif where == "block":
        line["payload"]["content"] = [value]
    else:
        line["payload"]["content"][0]["text"] = value

    got = parse(line)

    assert got.kind in ("ignored", "skipped", "bad", "message")


@pytest.mark.parametrize("value", [None, 1, True, [], {}, "A" * 36])
@pytest.mark.parametrize("where", ["id", "cwd", "payload"])
def test_a_session_meta_with_odd_values_never_raises(where, value):
    line = session_meta(new_session())
    if where == "payload":
        line["payload"] = value
    else:
        line["payload"][where] = value

    got = parse(line, first=True)

    assert got.kind in ("session", "bad")


@pytest.mark.parametrize("ordinal", [True, False, 1.0, -1, 2 ** 63, "3", None])
def test_an_invalid_ordinal_is_bad(ordinal):
    line = message(1, "user", ["texte"])
    line["ordinal"] = ordinal

    assert (parse(line).kind, parse(line).reason) == ("bad", "field")


@pytest.mark.parametrize("stamp", ["2026-11-27T12:00:00", "0001-01-01T00:00:00+01:00",
                                   "9999-12-31T23:59:59+00:00", "", "hier"])
def test_an_invalid_timestamp_is_bad(stamp):
    line = message(1, "user", ["texte"])
    line["timestamp"] = stamp

    assert (parse(line).kind, parse(line).reason) == ("bad", "field")


def test_a_deep_nesting_is_bad_json():
    data = b"[" * 200_000 + b"]" * 200_000

    assert (parse(data).kind, parse(data).reason) == ("bad", "json")


@pytest.mark.parametrize(("data", "reason"), [
    (b"\xff\xfe", "utf8"), (b"{", "json"), (b"[1]", "not_object"), (b"9" * 5000, "json"),
])
def test_undecodable_lines_are_bad(data, reason):
    assert (parse(data).kind, parse(data).reason) == ("bad", reason)


def test_a_bom_is_dropped_at_the_start_of_the_file_only():
    data = b"\xef\xbb\xbf" + json.dumps(session_meta(new_session())).encode()

    assert parse(data, first=True).kind == "session"
    assert parse(b"\xef\xbb\xbf" + json.dumps(message(1, "user", ["x"])).encode()).reason == "json"


@pytest.mark.parametrize("prefix", INJECTED)
def test_an_injected_block_is_dropped_and_the_others_kept(prefix):
    alone = parse(message(1, "user", [f"\n  {prefix} contenu"]))
    mixed = parse(message(2, "user", [f"{prefix} {ghp()} fin", "ma vraie question"]))
    last = parse(message(3, "user", ["question", f" {prefix}x"]))

    assert (alone.kind, alone.reason) == ("skipped", "injected")
    assert (mixed.kind, mixed.message.body, mixed.joins) == ("message", "ma vraie question", 1)
    assert last.message.body == "question"


def test_a_prefix_inside_a_block_is_not_injected():
    got = parse(message(1, "user", ["voici <environment_context> au milieu"]))

    assert got.kind == "message"


def test_a_prefix_in_an_assistant_message_is_kept():
    got = parse(message(1, "assistant", ["<environment_context> cité"]))

    assert got.kind == "message"


@pytest.mark.parametrize("role", ["developer", "system", "tool", "User"])
def test_other_roles_are_skipped(role):
    assert (parse(message(1, role, ["x"])).kind, parse(message(1, role, ["x"])).reason) == (
        "skipped", "role")


def test_images_or_empty_blocks_leave_an_empty_message():
    image = parse(message(1, "user", blocks=[{"type": "input_image", "image_url": "data:x"}]))
    blank = parse(message(2, "user", ["   ", "\n"]))
    wrong = parse(message(3, "user", blocks=[{"type": "output_text", "text": "x"}]))

    assert {(g.kind, g.reason) for g in (image, blank, wrong)} == {("skipped", "empty")}


def test_a_secret_split_between_two_blocks_masks_the_whole_message():
    secret = ghp()
    got = parse(message(1, "user", [f"voici {secret[:20]}", f"{secret[20:]} fin"]))

    assert got.message.body == "[REDACTED]" and got.message.redacted
    assert got.joins == 1


def test_an_old_message_is_skipped():
    got = parse(message(1, "user", ["x"], at=NOW - timedelta(days=40)))

    assert (got.kind, got.reason) == ("skipped", "old")


def test_session_meta_keeps_its_id_and_a_masked_cwd_only_at_the_start():
    session = new_session()
    got = parse(session_meta(session, cwd=f"F:\\Projet\\{ghp()}"), first=True)
    later = parse(session_meta(session), first=False)

    assert (got.kind, got.session_id) == ("session", session)
    assert ghp() not in got.workspace and "[REDACTED]" in got.workspace
    assert later is not None and later.kind == "ignored"


@pytest.mark.parametrize("session", ["A" * 8 + new_session()[8:], "pas-un-uuid",
                                     new_session().upper()])
def test_a_malformed_session_id_is_bad(session):
    got = parse(session_meta(session), first=True)

    assert (got.kind, got.reason) == ("bad", "field")


def test_forbidden_fields_never_reach_a_codex_line():
    marks = {name: marker() for name in (
        "base", "git", "creator", "turn", "reasoning", "tool", "event", "compacted", "world")}
    lines = [
        session_meta(new_session(), base_instructions=marks["base"],
                     git={"branch": marks["git"]}, creator_account_id=marks["creator"]),
        other(1, "turn_context", model=marks["turn"]),
        item(2, "reasoning", encrypted_content=marks["reasoning"]),
        item(3, "function_call_output", output=marks["tool"]),
        other(4, "event_msg", type="agent_message", message=marks["event"]),
        other(5, "compacted", message=marks["compacted"]),
        other(6, "world_state", state=marks["world"]),
    ]

    got = [parse(line, first=n == 0) for n, line in enumerate(lines)]

    assert [g.kind for g in got] == ["session"] + ["ignored"] * 6
    assert not any(m in repr(got) for m in marks.values())


@pytest.mark.parametrize("line", [
    message(1, "developer", ["consignes " * 500, "encore " * 500]),
    other(1, "turn_context", model="x"), other(1, "event_msg", type="user_message", message="x"),
    other(1, "compacted", message="x"), other(1, "world_state"),
    other(1, "inter_agent_communication_metadata"), other(1, "token_usage_record"),
    item(1, "reasoning", summary=[{"text": "x"}]), item(1, "function_call", arguments="{}"),
    session_meta(new_session()),  # a later session_meta
    message(1, "user", ["<environment_context> x", "# AGENTS.md instructions for y"]),
    message(1, "user", ["x"], at=NOW - timedelta(days=40)),
])
def test_rejected_lines_never_call_redact(redacts, line):
    parse(line)

    assert redacts == []


@pytest.mark.parametrize("blocks", [1, 2, 4, 8])
def test_a_message_of_k_blocks_costs_at_most_one_plus_four_per_join(redacts, blocks):
    got = parse(message(1, "assistant", [f"bloc {i} sans secret" for i in range(blocks)]))

    assert got.kind == "message"
    assert len(redacts) == 1 if blocks == 1 else len(redacts) <= 1 + 4 * (blocks - 1)
