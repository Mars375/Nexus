"""Full-text search over the conversation index (ADR-025 D5, PR 4).

The FTS5 syntax of the user is never passed on: every term of `q` becomes a quoted phrase
(inner quotes doubled), the terms are joined by `AND`, and the last one gets a prefix `*` when
its last token has at least 3 characters. The match string is always bound as a parameter.
A control character is refused (NUL makes FTS5 raise even inside quotes), more than 8 terms are
refused, and a term without any letter or digit is dropped (it would be an empty phrase, which
makes the whole `AND` match nothing). Refusals carry fixed French messages, never the query.

The snippet is bounded (`SNIPPET_MAX`): a single 20 000-character word would otherwise come
back whole. The cut never splits a `[REDACTED]` mark, and the `\\x02`/`\\x03` highlight marks of
`snippet()` always come back balanced.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from nexus.db import AwareDateTime

TERMS_MAX = 8
SNIPPET_MAX = 300
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_ALNUM = re.compile(r"[^\W_]")
# A token as `unicode61` sees it: letters and digits with their combining marks (a decomposed
# accent stays inside the token, which `remove_diacritics` folds).
_TOKEN = re.compile(r"(?:[^\W_]|[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯])+")
# A redaction mark, possibly with a highlight mark inside its brackets: cut whole or kept.
_ATOM = re.compile("\\[\x02?REDACTED\x03?\\]")
_OPEN, _CLOSE, _MORE = "\x02", "\x03", "…"
_MARK = "[REDACTED]"
# The end of a mark that opens a snippet window, `REDACTED` highlighted or not.
_LEAD_MARK = re.compile("\x02?REDACTED\x03?\\]")
_CONTEXT = 40  # characters kept before the first highlight when the snippet starts far from it

_SQL = (
    "SELECT m.id AS id, m.conversation_id AS conversation_id, m.at AS at, m.author AS author, "
    "m.role AS role, c.source AS source, c.title AS title, c.measured_at AS measured_at, "
    "snippet(conversation_fts, 0, char(2), char(3), '…', 24) AS snippet, "
    "bm25(conversation_fts) AS score "
    "FROM conversation_fts "
    "JOIN conversation_messages m ON m.id = conversation_fts.rowid "
    "JOIN conversations c ON c.id = m.conversation_id "
    "WHERE conversation_fts MATCH :match AND c.source IN :visible "
    "{source} ORDER BY score, m.id DESC LIMIT :limit"
)


class QueryRefused(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def build_match(q: str) -> str:
    """The FTS5 match string for `q`; `QueryRefused` when it cannot be searched."""
    if _CONTROL.search(q):
        raise QueryRefused("query_control_char", "q : caractère de contrôle interdit")
    terms = q.split()
    if len(terms) > TERMS_MAX:
        raise QueryRefused("query_too_many_terms", f"q : {TERMS_MAX} mots au plus")
    kept = [term for term in terms if _ALNUM.search(term)]
    if not kept:
        raise QueryRefused("query_empty", "q : au moins un mot (lettre ou chiffre) attendu")
    phrases = ['"' + term.replace('"', '""') + '"' for term in kept]
    last = _TOKEN.findall(kept[-1])[-1]
    if sum(not unicodedata.combining(char) for char in last) >= 3:
        phrases[-1] += "*"
    return " AND ".join(phrases)


def _balance(snippet: str) -> str:
    """Drop a mark that opens twice or closes nothing; close a mark left open."""
    out, open_ = [], False
    for char in snippet:
        if char == _OPEN:
            if open_:
                continue
            open_ = True
        elif char == _CLOSE:
            if not open_:
                continue
            open_ = False
        out.append(char)
    return "".join(out) + (_CLOSE if open_ else "")


def _outside_atoms(snippet: str, index: int, *, to_start: bool) -> int:
    """`index`, moved to the start (or the end) of a redaction mark it falls inside."""
    for atom in _ATOM.finditer(snippet):
        if atom.start() < index < atom.end():
            return atom.start() if to_start else atom.end()
    return index


def _whole_marks(snippet: str) -> str:
    """`snippet()` cuts on token bounds, not on the bounds of a redaction mark: a window that
    ends on `REDACTED` gives `[REDACTED…`, one that starts on it gives `REDACTED]`. The first is
    dropped, the second gets its bracket back, so no partial mark ever leaves."""
    more = snippet.endswith(_MORE)
    body = snippet[:-1] if more else snippet
    bracket = body.rfind("[")
    if bracket >= 0 and more:  # without the ellipsis SQLite cut nothing: the `[` is real text
        rest = body[bracket:].replace(_OPEN, "").replace(_CLOSE, "")
        if len(rest) < len(_MARK) and _MARK.startswith(rest):
            body, more = body[:bracket], True
    lead = _MORE if body.startswith(_MORE) else ""
    core = body[len(lead):]
    if _LEAD_MARK.match(core):  # highlighted or not: `[` goes first, as `_ATOM` expects
        core = "[" + core
    return lead + core + (_MORE if more else "")


def cut_snippet(snippet: str, limit: int = SNIPPET_MAX) -> str:
    """`snippet` balanced and at most `limit` characters, marks included."""
    snippet = _balance(_whole_marks(snippet))
    if len(snippet) <= limit:
        return snippet
    start, prefix = 0, ""
    first = snippet.find(_OPEN)
    if first > limit // 2:  # a huge word before the hit: start near the first highlight
        start = _outside_atoms(snippet, max(0, first - _CONTEXT), to_start=True)
        prefix = _MORE
    # Room for the leading and trailing ellipses and a closing mark.
    end = _outside_atoms(snippet, start + limit - len(prefix) - 2, to_start=True)
    cut = prefix + snippet[start:end] + _MORE
    return _balance(cut)


@dataclass(frozen=True)
class Hit:
    id: int
    conversation_id: int
    at: datetime
    author: str
    role: str
    source: str
    title: str | None
    measured_at: datetime
    snippet: str
    score: float


def run(session: Session, match: str, *, visible: Collection[str], source: str | None,
        limit: int) -> list[Hit]:
    """Best match first (bm25 ascending), then the newest message; rows read whole."""
    if not visible or (source is not None and source not in visible):
        return []
    statement = text(_SQL.format(source="AND c.source = :source" if source else "")).bindparams(
        bindparam("visible", expanding=True)).columns(
        at=AwareDateTime(), measured_at=AwareDateTime())
    params = {"match": match, "visible": sorted(visible), "limit": limit}
    if source:
        params["source"] = source
    rows = session.execute(statement, params).mappings().all()
    return [Hit(**{**row, "snippet": cut_snippet(row["snippet"] or "")}) for row in rows]
