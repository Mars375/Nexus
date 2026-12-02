"""`GET /api/conversations/search` (ADR-025 D5, PR 4): how `q` becomes an FTS5 query, hostile
input never gives a 500, the snippet is bounded and balanced, nothing secret or received leaks
into a response or a log."""

import logging
import random
import re
import sqlite3

import pytest
from conversations_api_support import detail, enabled_settings, raw_sql, secret, seed
from sqlalchemy.exc import OperationalError

from nexus.conversations import queries, search
from nexus.conversations.search import SNIPPET_MAX, QueryRefused, build_match, cut_snippet

SHAPE = re.compile(r'^("([^"]|"")*"\*?)( AND "([^"]|"")*"\*?)*$')
CONTROLS = [chr(c) for c in [*range(0x00, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20),
                             *range(0x7F, 0xA0)]]


@pytest.fixture
def settings(tmp_path):
    return enabled_settings(tmp_path)


def refused(q: str) -> str:
    with pytest.raises(QueryRefused) as caught:
        build_match(q)
    return caught.value.code


@pytest.mark.parametrize(("q", "match"), [
    ("bonjour", '"bonjour"*'), ("l'été", '''"l'été"*'''), ("ab", '"ab"'),
    ("foo-ab", '"foo-ab"'), ('il a dit "bonjour"', '"il" AND "a" AND "dit" AND """bonjour"""*'),
    ("bonjour --", '"bonjour"*'), ("NEAR(a b)", '"NEAR(a" AND "b)"'),
])
def test_build_match(q, match):
    assert build_match(q) == match


@pytest.mark.parametrize("q", ["--", "_", "***", '"', "   ", "\t\n", "- _ *"])
def test_no_letter_or_digit_is_empty(q):
    assert refused(q) == "query_empty"


def test_eight_terms_pass_nine_do_not():
    assert build_match(" ".join(["mot"] * 8)).count(" AND ") == 7
    assert refused(" ".join(["mot"] * 9)) == "query_too_many_terms"


def test_every_control_character_is_refused_and_blanks_separate():
    assert len(CONTROLS) == 62
    for char in CONTROLS:
        assert refused(f"mot{char}mot") == "query_control_char", hex(ord(char))
    for blank in ("\t", "\n", "\r", " ", " "):
        assert build_match(f"un{blank}deux") == '"un" AND "deux"*'


def test_the_output_always_has_the_quoted_shape():
    rng = random.Random(204)
    alphabet = list('"*^:()-+\\_ ab1éİı😀中​﻿́²') + ["NEAR", "AND", "OR", "NOT"]
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE f USING fts5(body, "
                 "tokenize='unicode61 remove_diacritics 2')")
    conn.execute("INSERT INTO f VALUES ('bonjour été ab1 😀 中文')")
    for _ in range(50_000):
        q = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 40)))
        try:
            match = build_match(q)
        except QueryRefused:
            continue
        assert SHAPE.match(match), q
        conn.execute("SELECT snippet(f, 0, char(2), char(3), '…', 24), bm25(f) FROM f "
                     "WHERE f MATCH ?", (match,)).fetchall()


def hits(client, q, **params):
    res = client.get("/api/conversations/search", params={"q": q, **params})
    assert res.status_code == 200, res.text
    return res.json()["hits"]


HOSTILE = ['"', '""', "NEAR(", "NEAR(a b)", "*", "-x", "x:y", "body:x", "^x", "AND", "OR NOT",
           "(", ")", "\\", "\x00", "a\x00b", "�", "😀", "中文", "x" * 200, "x" * 201, "",
           "\u0085", "a" + "́" * 50, "{body}: x", "rowid:1"]


def test_hostile_queries_never_give_a_500(client):
    seed(client, bodies=["bonjour été ab1 😀 中文 x:y"])
    for q in HOSTILE:
        res = client.get("/api/conversations/search", params={"q": q})
        assert res.status_code in (200, 422), (q, res.status_code)
        if res.status_code == 422 and isinstance(detail(res), dict):
            assert detail(res)["code"].startswith("query_")
    res = client.get("/api/conversations/search?q=%ff%fe")
    assert res.status_code in (200, 422)
    rng = random.Random(204)
    alphabet = list('"*^:()-+\\_ ab1é😀\x00\x1f\u0085') + ["NEAR", "AND"]
    for _ in range(3000):
        q = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 30)))
        assert client.get("/api/conversations/search", params={"q": q}).status_code != 500, q


def test_accents_and_case_fold(client):
    ref = seed(client, bodies=["un bel été"])
    assert [h["conversation"] for h in hits(client, "ETE")] == [ref]
    assert [h["conversation"] for h in hits(client, "ete")] == [ref]


def test_a_decomposed_accent_keeps_the_prefix_search(client):
    # Review of PR 4: `unicode61` keeps a combining accent inside its token.
    ref = seed(client, bodies=["la réunion de lundi"])
    for q in ("réu", "réu", "REU"):
        assert [h["conversation"] for h in hits(client, q)] == [ref], q
    assert build_match("réu") == '"réu"*'


def test_a_snippet_window_ending_or_starting_on_a_mark_keeps_it_whole(client):
    # Review of PR 4: `snippet()` cuts on token bounds, so its window can end inside a
    # `[REDACTED]` mark (`[REDACTED…`) or start inside it (`REDACTED]`).
    seed(client, bodies=["cible " + "a " * 22 + "[REDACTED] fin",
                         "debut [REDACTED] " + "b " * 30 + "second"])
    for q in ("cible", "second"):
        snippet = hits(client, q)[0]["snippet"]
        core = snippet.replace("\x02", "").replace("\x03", "")
        assert balanced(snippet), q
        for partial in re.finditer(r"\[?R?EDACTED\]?", core):
            assert partial.group() == "[REDACTED]", (q, snippet)
    assert cut_snippet("x [REDACTED…") == "x …"
    assert cut_snippet("…REDACTED] y") == "…[REDACTED] y"
    assert cut_snippet("x [\x02REDA…") == "x …"
    # Third review: without the ellipsis SQLite cut nothing, so a final `[` is real text.
    assert cut_snippet("\x02cible\x03 [") == "\x02cible\x03 ["
    assert cut_snippet("x [REDA") == "x [REDA"
    # Second review: a highlighted `REDACTED` that opens the window.
    assert cut_snippet("…\x02REDACTED\x03] y") == "…[\x02REDACTED\x03] y"
    assert cut_snippet("\x02REDACTED\x03] y") == "[\x02REDACTED\x03] y"


def test_a_highlighted_mark_that_opens_the_window_keeps_its_bracket(client):
    seed(client, bodies=["a " * 30 + "[REDACTED] " + "b " * 22 + "cible " + "c " * 30])
    snippet = hits(client, "REDACTED cible")[0]["snippet"]
    core = snippet.replace("\x02", "").replace("\x03", "")
    assert balanced(snippet) and "REDACTED" in core
    for partial in re.finditer(r"\[?R?EDACTED\]?", core):
        assert partial.group() == "[REDACTED]", snippet


def test_source_filter_limits_and_order(client):
    a = seed(client, session="a", bodies=["pont pont pont", "pont"])
    b = seed(client, session="b", source="codex", bodies=["pont"])
    assert {h["conversation"] for h in hits(client, "pont", source="codex")} == {b}
    found = hits(client, "pont")
    assert found[0]["conversation"] == a and found[0]["rank"] <= found[-1]["rank"]
    tail = [int(h["message"].removeprefix("nx-msg-")) for h in found[1:]]
    assert tail == sorted(tail, reverse=True)  # same bm25: newest id first
    assert len(hits(client, "pont", limit=1)) == 1
    for limit in ("0", "51"):
        res = client.get("/api/conversations/search", params={"q": "pont", "limit": limit})
        assert res.status_code == 422
    hit = found[0]
    assert hit["source"] == "claude-code" and hit["measured_at"] and hit["author"] == "loic"


def balanced(snippet: str) -> bool:
    depth = 0
    for char in snippet:
        if char == "\x02":
            depth += 1
        elif char == "\x03":
            depth -= 1
        if depth not in (0, 1):
            return False
    return depth == 0


def test_snippet_marks_are_present_and_balanced(client):
    seed(client, bodies=["le chat dort sur le chat du voisin"])
    snippet = hits(client, "chat")[0]["snippet"]
    assert snippet.count("\x02") == 2 and balanced(snippet)


def test_a_huge_word_gives_a_bounded_snippet(client):
    seed(client, bodies=["zq" + "a" * 15000, "x" * 9000 + " cible " + "y" * 6000])
    for q in ("zqaaa", "cible"):
        snippet = hits(client, q)[0]["snippet"]
        assert len(snippet) <= SNIPPET_MAX and balanced(snippet) and "\x02" in snippet, q


def test_a_seeded_mark_in_a_body_keeps_the_snippet_balanced(client):
    ref = seed(client, bodies=["mot cible ici"])
    # Ingestion drops \x02 and \x03: written by hand to simulate one.
    raw_sql(client, "UPDATE conversation_messages SET body = :b WHERE conversation_id = :c",
            b="mot \x02 cible \x03\x03 ici \x02", c=int(ref.removeprefix("nx-conv-")))
    snippet = hits(client, "cible")[0]["snippet"]
    assert balanced(snippet)


def test_cut_snippet_never_splits_a_redaction_mark():
    for pad in range(SNIPPET_MAX - 20, SNIPPET_MAX + 5):
        for redacted in ("[REDACTED]", "[\x02REDACTED\x03]", "\x02[REDACTED]\x03"):
            text = "a" * pad + redacted + "b" * 400
            out = cut_snippet(text)
            assert len(out) <= SNIPPET_MAX and balanced(out)
            core = out.replace("\x02", "").replace("\x03", "")
            assert "[REDACTED]" in core or "[" not in core, pad
    assert cut_snippet("\x02" + "a" * 1000).endswith("…\x03")
    assert cut_snippet("court \x02mot\x03") == "court \x02mot\x03"


def test_a_secret_is_never_found_nor_returned(client):
    ref = seed(client, bodies=[f"voici {secret()} fin", "propre"])
    for q in (secret(), secret().removeprefix("ghp_"), "ghp", "AAAAAAAAAA"):
        assert hits(client, q) == [], q
    for url in ("/api/conversations", f"/api/conversations/{ref}",
                f"/api/conversations/{ref}/messages", "/api/conversation-sources",
                "/api/conversations/search?q=voici"):
        res = client.get(url)
        assert res.status_code == 200 and secret() not in res.text, url


def test_no_received_query_reaches_a_log(client, caplog, monkeypatch):
    sentinel = "zqsentinelle"
    seed(client, bodies=[sentinel])
    caplog.set_level(logging.DEBUG)
    hits(client, sentinel)
    client.get("/api/conversations/search", params={"q": sentinel + "\x01"})

    def broken(*_args, **_kwargs):
        raise OperationalError("SELECT MATCH :m", {"m": sentinel}, sqlite3.OperationalError("x"))

    monkeypatch.setattr(search, "run", broken)
    assert client.get("/api/conversations/search", params={"q": sentinel}).status_code == 500
    # The test client logs its own request line (httpx): not the server.
    server = [r for r in caplog.records if not r.name.startswith("httpx")]
    assert server and not [r for r in server if sentinel in r.getMessage()]


@pytest.mark.parametrize(("orig", "status", "code"), [
    ("database is locked", 503, "index_busy"), ("disk I/O error", 500, "index_error"),
])
def test_a_database_error_is_a_fixed_answer(client, caplog, monkeypatch, orig, status, code):
    ref = seed(client)
    caplog.set_level(logging.DEBUG)

    def broken(*_args, **_kwargs):
        raise OperationalError("SELECT secret_sql", {"p": "zqparam"},
                               sqlite3.OperationalError(orig))

    for module, name in ((queries, "list_page"), (queries, "get_conversation"),
                         (queries, "message_page"), (queries, "source_counts"), (search, "run")):
        monkeypatch.setattr(module, name, broken)
    for url in ("/api/conversations", f"/api/conversations/{ref}",
                f"/api/conversations/{ref}/messages", "/api/conversations/search?q=bonjour",
                "/api/conversation-sources"):
        res = client.get(url)
        assert res.status_code == status, url
        assert detail(res)["code"] == code
        assert (res.headers.get("retry-after") == "1") == (status == 503)
    lines = [r.getMessage() for r in caplog.records if "conversations api" in r.getMessage()]
    assert len(lines) == 5
    assert not [r for r in caplog.records if "secret_sql" in r.getMessage()
                or "zqparam" in r.getMessage() or r.exc_info]


def test_a_final_bracket_of_a_whole_body_is_kept(client):
    # Third review of PR 4: the window covers the whole body, nothing was cut.
    seed(client, bodies=["cible ["])
    assert hits(client, "cible")[0]["snippet"] == "\x02cible\x03 ["
