"""Seeding helpers for the tests of the conversations API (ADR-025, PR 4).

The index is filled through the real write path (`masking.make_message`, then
`store.write_batch`), never with raw text in SQL; the few tests that need a state the ingestion
cannot produce (NULL instants, a `\\x02` in a body, a Hermes row) say so and use `raw_sql`.
Secrets are built at runtime. No source file is ever read: the roots set by `enabled_settings`
are never created, and the loop sleeps before its first tick.
"""

from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

from nexus.config import Settings
from nexus.conversations import masking, store
from nexus.conversations.state import CursorWrite, SessionMeta

T0 = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
_paths = itertools.count(1)


def enabled_settings(tmp_path: Path, **changes) -> Settings:
    """Both readers set (O3 hides the rows of a source without a setting); nothing is created."""
    return Settings(data_dir=tmp_path / "data", conv_claude_root=tmp_path / "projects",
                    conv_codex_root=tmp_path / "sessions", **changes)


def secret() -> str:
    return "ghp_" + "A" * 36


def factory(client):
    return client.app.state.sessionmaker


def seed(client, *, source: str = "claude-code", session: str = "s1",
         bodies: list[str] | None = None, start: datetime = T0,
         step: timedelta = timedelta(seconds=1), at: list[datetime] | None = None,
         title: str | None = None, workspace: str | None = None, role: str = "user",
         first: int = 0, ids: list[str] | None = None) -> str:
    """Ingest messages for one session; returns its `nx-conv-<n>`. `ids` replaces the default
    message ids `m<first + i>` (real shapes for the stable references of PR 7)."""
    bodies = bodies if bodies is not None else ["bonjour"]
    stamps = at or [start + i * step for i in range(len(bodies))]
    messages = [masking.make_message(external_id=ids[i] if ids else f"m{first + i}",
                                     role=role,
                                     author="loic" if role == "user" else "claude",
                                     at=stamps[i], text=body)
                for i, body in enumerate(bodies)]
    meta = SessionMeta(title=masking.mask_field(title, masking.TITLE_MAX), title_kind="custom",
                       workspace=masking.mask_field(workspace, masking.WORKSPACE_MAX)) \
        if title or workspace else None
    cursor = CursorWrite(path_key=f"p{next(_paths)}", file_id="1:1", size=0, mtime_ns=0,
                         byte_offset=0, head_sha256="0" * 64, covered_since=T0, state="ok")
    store.write_batch(factory(client), source=source, external_id=session, session_meta=meta,
                      messages=[m for m in messages if m is not None], cursor=cursor, now=T0)
    return ref_of(client, source, session)


def uuid_of(n: int) -> str:
    """An invented lower-case UUID, the shape of a real Claude or Codex id."""
    return f"{n:08x}-2a4d-4c3b-9e8f-{n:012x}"


def ref_of(client, source: str, session: str) -> str:
    with factory(client)() as s:
        row = s.execute(text("SELECT id FROM conversations WHERE source = :s AND "
                             "external_id = :e"), {"s": source, "e": session}).first()
    return f"nx-conv-{row[0]}"


def raw_sql(client, sql: str, **params):
    """A write the ingestion never makes (a state the tests need to simulate)."""
    with factory(client).begin() as s:
        return s.execute(text(sql), params)


def message_ids(client, ref: str) -> list[int]:
    with factory(client)() as s:
        return [r[0] for r in s.execute(text(
            "SELECT id FROM conversation_messages WHERE conversation_id = :c ORDER BY at, id"),
            {"c": int(ref.removeprefix("nx-conv-"))}).all()]


def without_roots(client) -> None:
    """Take every source setting away, as Loïc removing the environment variables would."""
    state = client.app.state.conversations
    state.settings = replace(state.settings, conv_claude_root=None, conv_codex_root=None,
                             conv_hermes_db=None)


def detail(res) -> dict:
    return res.json()["detail"]
