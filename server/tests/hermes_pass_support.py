"""Helpers for the Hermes pass tests (plan PR 6, tasks 7 to 10): a migrated `nexus.db`, an
invented `state.db` held by a writer, and one call of `hermes_pass`."""

from __future__ import annotations

import threading
from datetime import timedelta

from claude_sessions_support import NOW

from nexus.conversations import ingest_hermes
from nexus.conversations.cursor_rules import Policy
from nexus.conversations.state import ProcessState

POLICY = Policy.at(NOW, since_days=31, retention_days=31)
RECENT = NOW - timedelta(hours=2)


def run(db, base, *, policy=POLICY, state=None, now=NOW, stopping=None, sources=("cli",),
        helios_profile="default", **budgets):
    return ingest_hermes.hermes_pass(
        db.factory, base.path, policy, sources=sources, helios_profile=helios_profile,
        stopping=stopping or threading.Event(), state=state if state is not None
        else ProcessState(), now=now, **budgets)


def count(db, table="conversation_messages") -> int:
    return db.scalar(f"SELECT count(*) FROM {table}")


def cursor(db) -> tuple | None:
    rows = db.rows("SELECT last_row_id, window_from_id, state FROM conversation_cursors "
                   "WHERE source = 'hermes'")
    return rows[0] if rows else None


def ids(db) -> list[int]:
    return sorted(int(r[0]) for r in db.rows("SELECT external_id FROM conversation_messages"))
