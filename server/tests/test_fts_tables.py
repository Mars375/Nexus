"""The exact-name filter of the FTS tables (M1): the two FTS5 tables and their shadow tables are
hidden from Alembic, and nothing else."""

from nexus import fts_tables


def included(name: str, type_: str = "table") -> bool:
    return fts_tables.include_object(None, name, type_, True, None)


def test_the_fts_tables_are_exactly_the_ten_names():
    assert fts_tables.FTS_TABLES == {
        "conversation_fts", "conversation_fts_data", "conversation_fts_idx",
        "conversation_fts_docsize", "conversation_fts_config",
        "chat_fts", "chat_fts_data", "chat_fts_idx", "chat_fts_docsize", "chat_fts_config",
    }
    assert fts_tables.shadow_set(fts_tables.CHAT_FTS) | fts_tables.shadow_set(
        fts_tables.CONVERSATION_FTS
    ) == fts_tables.FTS_TABLES


def test_shadow_set_is_an_exact_set_never_a_prefix():
    assert fts_tables.shadow_set("x_fts") == {
        "x_fts", "x_fts_data", "x_fts_idx", "x_fts_docsize", "x_fts_config",
    }
    assert isinstance(fts_tables.shadow_set("x_fts"), frozenset)


def test_include_object_hides_only_the_fts_tables():
    assert not any(included(name) for name in fts_tables.FTS_TABLES)
    for name in ("chat_threads", "chat_messages", "conversations", "chat_fts_extra",
                 "conversation_fts_extra", "tasks"):
        assert included(name)
    assert included("chat_fts", "index")
    assert included("conversation_fts", "index")
