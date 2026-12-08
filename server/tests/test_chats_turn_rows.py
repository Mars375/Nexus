"""Strict attribution of the rows of a turn and the bodies of Helios's replies (plan lot 2 PR 3,
G11, G15, G16; cases C11 to C19). Pure: pages are built here as the gateway client keeps them."""

import unicodedata

import pytest
from chats_support import marker, secret

from nexus.chats import turn_rows
from nexus.chats.gateway_shapes import Page, Receipt
from nexus.conversations import masking
from nexus.secrets import REDACTED

SENT = "Réponds OK, s'il te plaît"


def row(row_id, role, text, **extra) -> dict:
    return {"row_kind": "message", "row_id": row_id, "role": role, "text": text} | extra


def page(*rows, reset=False) -> Page:
    return Page(rows=tuple(rows), next_cursor="c", reset=reset)


def attribute(*rows, sent=SENT):
    return turn_rows.attribute([page(*rows)], sent)


def bodies(found) -> list[str]:
    return [reply.body for reply in found.replies]


def terminal(outcome) -> Receipt:
    return Receipt(status="terminal", outcome=outcome, execution_generation=1)


# --- C11: one user row with the exact text ------------------------------------------------------


def test_attribution_single_user_row():
    found = attribute(row(10, "user", SENT), row(11, "assistant", "OK"),
                      row(12, "assistant", "Autre chose ?"))
    assert found.user_row_id == 10
    assert [r.row_id for r in found.replies] == [11, 12]
    assert bodies(found) == ["OK", "Autre chose ?"]
    assert not any(r.redacted or r.truncated for r in found.replies)


def test_attribution_reads_across_pages_in_order():
    pages = [page(row(3, "user", SENT)), page(row(4, "assistant", "un")),
             page(row(5, "assistant", "deux")), page()]
    found = turn_rows.attribute(pages, SENT)
    assert bodies(found) == ["un", "deux"]


def test_a_user_row_alone_is_attributed_without_replies():
    found = attribute(row(1, "user", SENT))
    assert found.user_row_id == 1 and found.replies == ()


@pytest.mark.parametrize("rows", [
    [],
    [row(1, "assistant", "OK")],
    [row(1, "system", "contexte")],
])
def test_no_user_row_is_ambiguous(rows):
    assert attribute(*rows) is turn_rows.AMBIGUOUS


# --- C12: a foreign user row --------------------------------------------------------------------


@pytest.mark.parametrize("rows", [
    [row(1, "user", SENT), row(2, "user", SENT), row(3, "assistant", "OK")],
    [row(1, "user", SENT), row(2, "assistant", "OK"), row(3, "user", SENT)],
    [row(1, "user", "autre chose"), row(2, "user", SENT), row(3, "assistant", "OK")],
    [row(1, "user", SENT), row(2, "user", "du TUI"), row(3, "assistant", "OK")],
    [row(1, "user", SENT, display_kind="hidden"), row(2, "user", SENT)],
    [row(1, "user", "caché", display_kind="hidden"), row(2, "user", SENT)],
])
def test_attribution_foreign_user_row(rows):
    assert attribute(*rows) is turn_rows.AMBIGUOUS


# --- C13: rows of another turn before ours ------------------------------------------------------


@pytest.mark.parametrize("role", ["assistant", "tool"])
def test_attribution_rows_of_another_turn(role):
    assert attribute(row(1, role, "reste d'un tour abandonné"), row(2, "user", SENT),
                     row(3, "assistant", "OK")) is turn_rows.AMBIGUOUS


def test_a_system_row_before_ours_is_not_another_turn():
    found = attribute(row(1, "system", "contexte"), row(2, "user", SENT),
                      row(3, "assistant", "OK"))
    assert bodies(found) == ["OK"]


# --- C14: strict shapes -------------------------------------------------------------------------


def test_a_reset_page_is_ambiguous():
    pages = [page(row(1, "user", SENT)), page(row(2, "assistant", "OK"), reset=True)]
    assert turn_rows.attribute(pages, SENT) is turn_rows.AMBIGUOUS


def test_compaction_rows_are_skipped():
    found = attribute({"row_kind": "compaction", "text": "résumé"}, row(1, "user", SENT),
                      {"row_kind": "compaction", "row_id": 1}, row(2, "assistant", "OK"))
    assert found.user_row_id == 1 and bodies(found) == ["OK"]


@pytest.mark.parametrize("bad", [
    row(None, "assistant", "OK"),
    row(True, "assistant", "OK"),
    row("7", "assistant", "OK"),
    row(7.0, "assistant", "OK"),
    {"row_id": 7, "role": "assistant", "text": "OK"},  # row_kind missing
    row(7, "assistant", "OK", row_kind="summary"),
    row(7, None, "OK"),
    row(7, 3, "OK"),
    "pas un objet",
    ["row_id", 7],
])
def test_attribution_strict_shapes(bad):
    assert attribute(row(1, "user", SENT), bad) is turn_rows.AMBIGUOUS


def test_two_equal_row_ids_are_ambiguous():
    assert attribute(row(1, "user", SENT), row(2, "assistant", "OK"),
                     row(2, "assistant", "OK")) is turn_rows.AMBIGUOUS


# --- C15: the exact text ------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    SENT + " ", " " + SENT, SENT.upper(), unicodedata.normalize("NFD", SENT), None, 42,
])
def test_attribution_exact_text(text):
    assert unicodedata.is_normalized("NFC", SENT)
    assert attribute(row(1, "user", text), row(2, "assistant", "OK")) is turn_rows.AMBIGUOUS


# --- C16: what a reply is -----------------------------------------------------------------------


def test_attribution_skips_and_marks():
    found = attribute(
        row(1, "user", SENT),
        row(2, "tool", "sortie d'un outil"),
        row(3, "assistant", "réflexion", display_kind="reasoning"),
        row(4, "assistant", ""),
        row(5, "assistant", "  \n\t "),
        row(6, "assistant", None),
        row(7, "assistant", "OK", truncated=True),
        row(8, "assistant", "suite", truncated="yes"),
        row(9, "system", "note"),
    )
    assert [r.row_id for r in found.replies] == [7, 8]
    assert [r.truncated for r in found.replies] == [True, False]


# --- C17: bounded -------------------------------------------------------------------------------


def test_attribution_bounded():
    rows = [row(1, "user", SENT)] + [row(i, "assistant", f"r{i}") for i in range(2, 502)]
    assert len(attribute(*rows).replies) == turn_rows.REPLIES_MAX == 500
    rows.append(row(502, "assistant", "de trop"))
    assert attribute(*rows) is turn_rows.AMBIGUOUS


# --- C18: incoming bodies -----------------------------------------------------------------------


def test_incoming_bodies():
    token, mark = secret(), marker()
    found = attribute(
        row(1, "user", SENT),
        row(2, "assistant", f"{mark} voici la clé {token}"),
        row(3, "assistant", "x" * 16001),
        row(4, "assistant", "a\x00b\x02c\x03d"),
        row(5, "assistant", "\x00\x02 \x03"),
    )
    first, long, controls = found.replies
    assert first.redacted and token not in first.body and REDACTED in first.body
    assert mark in first.body
    assert long.truncated and len(long.body) == 16000 and not long.redacted
    assert controls.body == "abcd"
    assert [r.row_id for r in found.replies] == [2, 3, 4]  # 5 is nothing once masked


def test_mask_text_is_mask_then_cut():
    assert masking.mask_text("  bonjour  ") == ("bonjour", False, False)
    assert masking.mask_text(" \x00 ") is None
    # The mark straddles the cut: it is dropped whole, never split.
    assert masking.mask_text("y" * 30 + " " + secret(), 35) == ("y" * 30 + " ", True, True)


def test_nothing_received_reaches_a_repr():
    token = secret()
    found = attribute(row(1, "user", SENT), row(2, "assistant", f"clé {token} zqreply"))
    text = repr(found) + repr(found.replies) + str(found)
    assert "zqreply" not in text and token not in text and SENT not in text


# --- C19: the issue of a terminal receipt -------------------------------------------------------


def test_completed_without_reply_is_not_answered():
    alone = attribute(row(1, "user", SENT))
    assert turn_rows.conclude(terminal("completed"), alone) == turn_rows.Conclusion(
        "unknown", "foreign_rows", None, ())
    for outcome, state, code in [("failed", "failed_after_submit", "turn_failed"),
                                 ("interrupted", "cancelled", "turn_interrupted"),
                                 ("cancelled", "cancelled", "turn_interrupted"),
                                 (None, "failed_after_submit", "turn_outcome_unknown")]:
        done = turn_rows.conclude(terminal(outcome), alone)
        assert (done.state, done.code, done.user_row_id, done.replies) == (state, code, 1, ())


def test_conclude_keeps_the_replies_of_every_end():
    found = attribute(row(1, "user", SENT), row(2, "assistant", "partiel"))
    for outcome, state in [("completed", "answered"), ("interrupted", "cancelled"),
                           ("failed", "failed_after_submit"), ("bizarre", "failed_after_submit")]:
        done = turn_rows.conclude(terminal(outcome), found)
        assert done.state == state and done.user_row_id == 1 and bodies(done) == ["partiel"]


def test_conclude_ambiguous_stores_nothing():
    for outcome in ["completed", "failed", "interrupted", None]:
        done = turn_rows.conclude(terminal(outcome), turn_rows.AMBIGUOUS)
        assert done == turn_rows.Conclusion("unknown", "foreign_rows", None, ())


@pytest.mark.parametrize("status", ["queued", "started", "unknown"])
def test_conclude_needs_a_terminal_receipt(status):
    found = attribute(row(1, "user", SENT), row(2, "assistant", "OK"))
    with pytest.raises(ValueError):
        turn_rows.conclude(Receipt(status=status, outcome="completed", execution_generation=1),
                           found)
