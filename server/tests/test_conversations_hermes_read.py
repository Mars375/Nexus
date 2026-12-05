"""Read-only access to a fake Hermes `state.db` (plan PR 6, task 2; spec §5.3, §15.2).

The stop condition of §15.2: a `mode=ro` read must leave `state.db` (bytes, mtime) and the
size of its `-wal` alone. Every base here is invented, under `tmp_path`.
"""

import os
import sqlite3
import sys
from types import SimpleNamespace

import pytest
from conversations_support import symlink_or_skip
from hermes_db_support import HermesDb

from nexus.conversations import paths, read_hermes

WINDOWS = sys.platform == "win32"


def root_of(base: HermesDb) -> paths.Root:
    return paths.check_root(base.path, "hermes")


def count_messages(base: HermesDb) -> int:
    root = root_of(base)
    assert read_hermes.check_companions(root) is None
    with read_hermes.connect(root) as conn:
        cur = conn.execute("SELECT count(*) FROM messages")
        try:
            return cur.fetchone()[0]
        finally:
            cur.close()


def test_a_read_under_a_running_writer_leaves_the_base_and_its_wal_alone(tmp_path):
    base = HermesDb(tmp_path)
    session = base.session()
    for i in range(20):
        base.message(session, "user", f"message {i}")
    before = base.snapshot()

    assert count_messages(base) == 20

    after = base.snapshot()
    assert after == before
    assert "state.db-journal" not in after.names
    assert before.wal_size is not None and before.wal_size > 0


def test_an_idle_base_is_not_opened_and_nothing_is_created(tmp_path):
    base = HermesDb(tmp_path)
    base.message(base.session(), "user", "bonjour")
    base.release()
    names = sorted(os.listdir(base.dir))
    assert names == ["state.db"]

    assert read_hermes.check_companions(root_of(base)) == "hermes_idle"

    assert sorted(os.listdir(base.dir)) == names


@pytest.mark.parametrize("kept", ["state.db-wal", "state.db-shm"])
def test_one_companion_alone_is_idle_too(tmp_path, kept):
    base = HermesDb(tmp_path, held=False)
    (base.dir / kept).write_bytes(b"")

    assert read_hermes.check_companions(root_of(base)) == "hermes_idle"


def placeholders(tmp_path):
    folder = tmp_path / "hermes"
    folder.mkdir()
    for name in ("state.db", "state.db-wal", "state.db-shm"):
        (folder / name).write_bytes(b"")
    return folder


def test_a_hard_linked_base_is_refused(tmp_path):
    folder = placeholders(tmp_path)
    os.link(folder / "state.db", tmp_path / "copy.db")

    with pytest.raises(paths.SourceRefused) as refused:
        paths.check_root(folder / "state.db", "hermes")

    assert refused.value.code == "root_hard_linked"


def test_a_symlinked_wal_is_refused(tmp_path):
    folder = placeholders(tmp_path)
    root = paths.check_root(folder / "state.db", "hermes")
    assert read_hermes.check_companions(root) is None
    other = tmp_path / "other-wal"
    other.write_bytes(b"")
    (folder / "state.db-wal").unlink()
    symlink_or_skip(folder / "state.db-wal", other, directory=False)

    assert read_hermes.check_companions(root) == "companion_refused"


def test_a_hard_linked_shm_is_refused(tmp_path):
    folder = placeholders(tmp_path)
    os.link(folder / "state.db-shm", tmp_path / "copy-shm")

    root = paths.check_root(folder / "state.db", "hermes")

    assert read_hermes.check_companions(root) == "companion_refused"


def test_a_companion_that_is_a_folder_is_refused(tmp_path):
    folder = placeholders(tmp_path)
    (folder / "state.db-shm").unlink()
    (folder / "state.db-shm").mkdir()

    root = paths.check_root(folder / "state.db", "hermes")

    assert read_hermes.check_companions(root) == "companion_refused"


SPECIAL = ["a#b %c [d]"] + ([] if WINDOWS else ["q?x=1&mode=rw"])


@pytest.mark.parametrize("folder", SPECIAL)
def test_a_path_with_uri_characters_opens_as_is(tmp_path, folder):
    base = HermesDb(tmp_path, folder=folder)
    base.message(base.session(), "user", "bonjour")
    before = base.snapshot()

    assert count_messages(base) == 1
    assert base.snapshot() == before


def test_an_identity_changed_before_the_connection_is_refused(tmp_path, monkeypatch):
    base = HermesDb(tmp_path)
    root = root_of(base)
    real = os.lstat

    def swapped(path, *args, **kwargs):
        info = real(path, *args, **kwargs)
        return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino + 1,
                               st_nlink=info.st_nlink, st_mode=info.st_mode)

    monkeypatch.setattr(read_hermes.os, "lstat", swapped)
    with pytest.raises(paths.SourceRefused) as refused, read_hermes.connect(root):
        pass

    assert refused.value.code == "root_substituted"


def test_a_base_gone_right_after_the_connection_is_refused_not_raised(tmp_path, monkeypatch):
    base = HermesDb(tmp_path)
    root = root_of(base)

    def gone(path, *args, **kwargs):
        raise FileNotFoundError(path)

    monkeypatch.setattr(read_hermes.os, "lstat", gone)
    with pytest.raises(paths.SourceRefused) as refused, read_hermes.connect(root):
        pass

    assert refused.value.code == "root_substituted"


def traced(monkeypatch) -> list[str]:
    statements: list[str] = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(read_hermes.sqlite3, "connect", connect)
    return statements


def assert_read_only(statements: list[str]) -> None:
    assert statements
    for sql in statements:
        upper = " ".join(sql.split()).upper()
        assert upper.startswith(("SELECT ", "PRAGMA ")), sql
        if upper.startswith("PRAGMA "):
            assert upper.split()[1].split("(")[0].split("=")[0] in (
                "QUERY_ONLY", "BUSY_TIMEOUT", "TABLE_INFO"), sql
        for word in ("INSERT", "UPDATE", "DELETE", "JOURNAL_MODE", "WAL_CHECKPOINT",
                     "SCHEMA_VERSION", "SQLITE_SEQUENCE", "*"):
            assert word not in upper.replace("COUNT(*)", ""), sql


def test_connect_and_the_schema_check_emit_read_only_statements(tmp_path, monkeypatch):
    base = HermesDb(tmp_path)
    statements = traced(monkeypatch)

    with read_hermes.connect(root_of(base)) as conn:
        assert read_hermes.check_schema(conn)

    assert_read_only(statements)
    assert any("QUERY_ONLY" in s.upper() for s in statements)


def test_the_connection_is_closed_on_exit(tmp_path):
    base = HermesDb(tmp_path)
    with read_hermes.connect(root_of(base)) as conn:
        assert read_hermes.check_schema(conn)
    base.release()

    os.replace(base.path, base.dir / "state.old")

    assert (base.dir / "state.old").exists()


@pytest.mark.parametrize("dropped", ["messages.display_kind", "sessions.hidden",
                                     "messages.active", "sessions.auto_archived",
                                     "messages.compacted", "messages.timestamp"])
def test_a_missing_column_fails_the_schema_check(tmp_path, dropped):
    base = HermesDb(tmp_path, drop=(dropped,))

    with read_hermes.connect(root_of(base)) as conn:
        assert not read_hermes.check_schema(conn)


def test_a_text_message_id_fails_the_schema_check(tmp_path):
    base = HermesDb(tmp_path, id_type="TEXT")

    with read_hermes.connect(root_of(base)) as conn:
        assert not read_hermes.check_schema(conn)


def test_the_full_schema_passes(tmp_path):
    base = HermesDb(tmp_path)

    with read_hermes.connect(root_of(base)) as conn:
        assert read_hermes.check_schema(conn)
