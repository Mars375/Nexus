"""A secret split at the boundary of a block Codex injected never reaches the index.

Injected blocks are dropped before the join (`parse_codex`), so a secret whose head ends an
injected block and whose tail starts the next kept block would lose its head and keep its tail
unmasked. Each boundary between an injected block and an adjacent kept one is judged like a
join of `join_blocks`. Each kind of seeded secret is cut at a few positions: no piece of 8
characters of its confidential value may remain in the stored body."""

import json
from datetime import timedelta

import pytest
from claude_sessions_support import NOW
from codex_sessions_support import message
from test_conversations_join_sweep import one_of_each_kind

from nexus.conversations.parse_codex import INJECTED, parse_line


def body(parts: list[str]) -> str:
    data = json.dumps(message(1, "user", parts)).encode()
    got = parse_line(data, at_file_start=False, not_before=NOW - timedelta(days=31))
    return "" if got.message is None else got.message.body.replace("\n", "")


def positions(whole: str) -> list[int]:
    return sorted({1, len(whole) // 4, len(whole) // 2, 3 * len(whole) // 4, len(whole) - 1})


@pytest.mark.parametrize("prefix", INJECTED)
@pytest.mark.parametrize("secret", one_of_each_kind(), ids=lambda s: s.whole[:6])
def test_no_piece_of_a_secret_split_at_an_injected_boundary_is_left(secret, prefix):
    whole, value = secret.whole, secret.value
    pieces = [value[i:i + 8] for i in range(max(1, len(value) - 7))]
    injected = f"{prefix} contexte"
    for i in positions(whole):
        cases = [
            [f"{prefix} {whole[:i]}", whole[i:]],  # injected | kept
            [f"{prefix} {whole[:i]}", f"{whole[i:]} suite"],
            [f"voir {whole[:i]}", injected, f"{whole[i:]} suite"],  # kept | injected | kept
            ["voir", f"{prefix} {whole[:i]}", whole[i:], injected],
        ]
        # Review of PR 3: a secret over an injected block and two kept blocks.
        for j in sorted({i, (i + len(whole)) // 2}):
            if i < j < len(whole):
                cases += [
                    [f"{prefix} {whole[:i]}", whole[i:j], whole[j:]],
                    # An injected block starts with its prefix: the tail of a secret can never
                    # follow it glued, so the split goes around it.
                    [whole[:i], injected, whole[i:j], whole[j:]],
                    [whole[:i], whole[i:j], injected, whole[j:]],
                ]
        for parts in cases:
            out = body(parts)
            assert not [p for p in pieces if p in out], parts
    for parts in ([f"voir {whole}", injected], [injected, f"{whole} fin"]):  # kept | injected
        assert not [p for p in pieces if p in body(parts)], parts


@pytest.mark.parametrize("prefix", INJECTED)
def test_a_benign_injected_block_leaves_the_kept_text_intact(prefix):
    assert body([f"{prefix} cwd=F:\\Projet", "ma vraie question"]) == "ma vraie question"
    assert body(["question", f"{prefix} fin"]) == "question"
    assert body(["un", f"{prefix} x", "deux"]) == "undeux"


def test_more_joins_than_the_cap_mask_the_message_whole_at_a_bounded_cost(monkeypatch):
    # Review of PR 3: alternating injected and kept blocks must not judge an unbounded number
    # of boundaries; past the join cap of `join_blocks` the message is masked whole.
    from nexus.conversations import masking

    calls = []
    real = masking.redact
    monkeypatch.setattr(masking, "redact", lambda text: calls.append(1) or real(text))
    parts = [part for n in range(300) for part in (f"{INJECTED[0]} {n}", f"mot{n}")]
    data = json.dumps(message(1, "user", parts)).encode()
    got = parse_line(data, at_file_start=False, not_before=NOW - timedelta(days=31))
    assert got.message is not None and got.message.redacted
    assert got.message.body == "[REDACTED]"
    assert len(calls) <= 2
