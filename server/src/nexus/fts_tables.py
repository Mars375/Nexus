"""Names of the FTS5 tables created in raw SQL, and the Alembic filter that hides them (M1).

`conversation_fts` (migration 0010, the rebuildable index) and `chat_fts` (migration 0012, the
native chat) are virtual tables outside `Base.metadata`: `include_object` hides exactly them and
their four shadow tables from `compare_metadata`, by exact name, never by prefix. Pure: this
module imports no model, so `migrations/env.py` and the tests can use it without a cycle.
"""

from __future__ import annotations

CONVERSATION_FTS = "conversation_fts"
CHAT_FTS = "chat_fts"
_SHADOW_PARTS = ("data", "idx", "docsize", "config")


def shadow_set(fts: str) -> frozenset[str]:
    """The FTS5 table and its four shadow tables: an exact set, never a prefix."""
    return frozenset({fts, *(f"{fts}_{part}" for part in _SHADOW_PARTS)})


FTS_TABLES = shadow_set(CONVERSATION_FTS) | shadow_set(CHAT_FTS)


def include_object(_object, name, type_, _reflected, _compare_to) -> bool:
    """Alembic filter: hide the FTS tables (created in raw SQL), nothing else."""
    return not (type_ == "table" and name in FTS_TABLES)
