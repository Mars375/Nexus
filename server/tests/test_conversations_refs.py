"""Stable references of an indexed message (ADR-025 D12, PR 7 T1): one rule per source, the
full pattern only, and a reference never changed by the masking."""

import random
import uuid

import pytest

from nexus import secrets
from nexus.conversations import refs

S = "0b6c7f1e-2a4d-4c3b-9e8f-1a2b3c4d5e6f"
M = "1c6c7f1e-2a4d-4c3b-9e8f-1a2b3c4d5e6f"


@pytest.mark.parametrize(("source", "session", "message", "expected"), [
    ("claude-code", S, M, f"claude-session:{S}/{M}"),
    ("codex", S, "0", f"codex-session:{S}/0"),
    ("codex", S, "9223372036854775807", f"codex-session:{S}/9223372036854775807"),
    ("hermes", "20261105_143022_a1b2c3", "48213",
     "hermes-session:20261105_143022_a1b2c3/48213"),
    ("hermes", "a", "1", "hermes-session:a/1"),
])
def test_the_real_shape_of_each_source_passes(source, session, message, expected):
    assert refs.message_ref(source, session, message) == expected
    assert refs.is_message_ref(expected)


@pytest.mark.parametrize(("source", "session", "message"), [
    ("claude-code", S.upper(), M),
    ("claude-code", S, M.upper()),
    ("claude-code", S[:-1], M),
    ("claude-code", S, "m0"),
    ("claude-code", "s1", M),
    ("claude-code", S, ""),
    ("claude-code", S, f"{M}/x"),
    ("claude-code", S, f" {M}"),
    ("codex", S, "01"),
    ("codex", S, "-1"),
    ("codex", S, "1" * 20),
    ("codex", S, ""),
    ("codex", S, "1 "),
    ("codex", S.upper(), "1"),
    ("hermes", "s1", "0"),
    ("hermes", "s1", "01"),
    ("hermes", "S1", "1"),
    ("hermes", "_s", "1"),
    ("hermes", "s" * 129, "1"),
    ("hermes", "s 1", "1"),
    ("hermes", "s/1", "1"),
    ("hermes", "", "1"),
    ("hermes", "s1", ""),
    ("unknown", S, M),
])
def test_a_shape_outside_the_rule_gives_none(source, session, message):
    assert refs.message_ref(source, session, message) is None


@pytest.mark.parametrize("raw", [
    f"claude-session:{S}#{M}",
    f"codex-session:{S}/{M}",
    f"hermes-session:{S}/{M}",
    f"claude-session:{S}/{M}/",
    f"claude-session:{S}/{M} ",
    f" claude-session:{S}/{M}",
    f"CLAUDE-session:{S}/{M}",
    f"claude-session:{S}",
    "codex-session:" + S + "/01",
    "hermes-session:s1/0",
    "",
])
def test_is_message_ref_needs_the_whole_pattern(raw):
    assert not refs.is_message_ref(raw)


def test_the_longest_references_fit_the_column():
    assert len(refs.message_ref("claude-code", S, M)) == 88
    assert len(refs.message_ref("codex", S, "9" * 19)) == 70
    assert len(refs.message_ref("hermes", "a" * 128, "9" * 19)) == 163 <= 200


def test_the_masking_leaves_real_references_unchanged():
    rng = random.Random(20261206)

    def uid() -> str:
        return str(uuid.UUID(int=rng.getrandbits(128), version=4))

    for _ in range(1000):
        ref = refs.message_ref("claude-code", uid(), uid())
        assert ref is not None and secrets.redact(ref) == (ref, [])
    for _ in range(1000):
        ref = refs.message_ref("codex", uid(), str(rng.randrange(0, 1 << 63)))
        assert ref is not None and secrets.redact(ref) == (ref, [])
    ref = "hermes-session:20261105_143022_a1b2c3/48213"
    assert secrets.redact(ref) == (ref, [])


def test_a_session_flagged_by_the_masking_gives_none():
    flagged = "ghp_" + "a" * 36
    assert secrets.redact(f"hermes-session:{flagged}/1")[1]
    assert refs.message_ref("hermes", flagged, "1") is None


@pytest.mark.parametrize(("source", "prefix"), [
    ("claude-code", "claude"), ("codex", "codex"), ("hermes", "hermes"),
])
def test_session_ref_keeps_the_conversation_format(source, prefix):
    assert refs.session_ref(source, "s1") == f"{prefix}-session:s1"
