"""Extraction of one Hermes row (plan PR 6 §7, task 3) and the SQL filters (task 4).

`parse_row` is pure: the rows are tuples built by hand, in the shape of the reader's query
(text as bytes, P13). The filter tests run the real queries on an invented `state.db`.
"""

import math
from datetime import UTC, datetime, timedelta

import pytest
from hermes_db_support import HermesDb

from nexus.conversations import parse_hermes, paths, read_hermes
from nexus.conversations.masking import BODY_MAX, TITLE_MAX
from nexus.conversations.parse_hermes import parse_row, valid_session_id
from nexus.secrets import redact

AT = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
NOT_BEFORE = AT - timedelta(days=31)
SESSION = "20261105_143022_a1b2c3"


def ghp() -> str:
    return "ghp_" + "A" * 36


def row(*, id=7, session=SESSION, role="user", ts=None, content="bonjour", source="cli",
        title=None, cwd=None, profile="default"):
    def b(value):
        return value.encode("utf-8") if isinstance(value, str) else value
    return (id, b(session), b(role), AT.timestamp() if ts is None else ts, b(content),
            b(source), b(title), b(cwd), b(profile))


def parse(r, *, helios_profile="default", not_before=NOT_BEFORE, metas=None):
    return parse_row(r, helios_profile=helios_profile, not_before=not_before, metas=metas)


def test_a_user_message_is_kept_with_an_unverified_author():
    got = parse(row())

    assert (got.kind, got.reason, got.session_id) == ("message", None, SESSION)
    m = got.message
    assert (m.external_id, m.role, m.author, m.at, m.body) == ("7", "user", "unknown", AT,
                                                               "bonjour")
    assert m.model is None
    assert got.meta.channel == "cli" and got.meta.title_kind == "custom"


@pytest.mark.parametrize(("profile", "helios", "author"), [
    ("default", "default", "helios"),
    ("other", "default", "hermes"),
    (None, "default", "hermes"),
    ("mnema", "mnema", "helios"),
    ("default", "mnema", "hermes"),
])
def test_the_assistant_author_follows_the_helios_profile(profile, helios, author):
    got = parse(row(role="assistant", profile=profile), helios_profile=helios)

    assert got.message.author == author


def test_title_and_folder_are_masked_and_cut():
    secret = ghp()
    got = parse(row(title=f"titre {secret} " + "t" * 400, cwd=f"F:\\Projet\\{secret}"))

    assert secret not in got.meta.title and secret not in got.meta.workspace
    assert "[REDACTED]" in got.meta.title and len(got.meta.title) <= TITLE_MAX


def test_an_undecodable_title_or_folder_becomes_none():
    got = parse(row(title=b"\xff\xfe", cwd=b"\xff"))

    assert got.kind == "message"
    assert (got.meta.title, got.meta.workspace) == (None, None)


def test_a_long_message_is_masked_then_cut_without_splitting_a_secret():
    secret = ghp()
    text = "a" * (BODY_MAX - 10) + " " + secret + " " + "b" * 50

    got = parse(row(content=text))

    m = got.message
    assert m.truncated and m.redacted and len(m.body) <= BODY_MAX
    assert secret not in m.body and "ghp_" not in m.body


@pytest.mark.parametrize("ts", [math.nan, math.inf, -math.inf, -5.0, 0, 253402300800, "12",
                                None, True, 32503680000, 253402300799])
def test_a_bad_timestamp_is_a_bad_field(ts):
    r = row()
    got = parse((*r[:3], ts, *r[4:]))

    assert (got.kind, got.reason) == ("bad", "field")


def test_an_integer_timestamp_is_admitted():
    got = parse(row(ts=int(AT.timestamp())))

    assert got.kind == "message" and got.message.at == AT


def test_a_message_older_than_the_retention_is_skipped_unmasked(monkeypatch):
    called = []
    monkeypatch.setattr(parse_hermes, "make_message",
                        lambda **kw: called.append(kw))  # never reached

    got = parse(row(ts=(NOT_BEFORE - timedelta(seconds=1)).timestamp()))

    assert (got.kind, got.reason) == ("skip", "old")
    assert called == []


def test_non_utf8_content_is_bad_utf8():
    got = parse(row(content=b"ok \xff"))

    assert (got.kind, got.reason) == ("bad", "utf8")


def test_content_empty_once_masked_is_skipped():
    got = parse(row(content="  \x00 "))

    assert (got.kind, got.reason) == ("skip", "empty")


def test_an_unknown_role_is_a_bad_field():
    assert parse(row(role="tool")).reason == "field"


@pytest.mark.parametrize("session", [
    "20261105_143022_A1B2C3",  # capitals
    "a" * 129,
    "",
    "_leading",
    "ab cd",
    b"caf\xc3\xa9",
    b"\xff",
])
def test_a_session_id_outside_the_pattern_is_bad(session):
    got = parse(row(session=session))

    assert (got.kind, got.reason) == ("bad", "session_id")


def test_a_session_id_flagged_by_redact_in_a_reference_is_bad():
    lookalike = "ghp_" + "a" * 36  # lowercase: fits the id pattern, flagged as a token
    assert redact(f"hermes-session:{lookalike}/1")[1]

    got = parse(row(session=lookalike))

    assert (got.kind, got.reason) == ("bad", "session_id")
    assert not valid_session_id(lookalike)


def test_the_real_cli_shape_survives_redact_in_a_reference():
    reference = "hermes-session:20261105_143022_a1b2c3/48213"  # invented values, real shape

    assert redact(reference) == (reference, [])
    assert valid_session_id("20261105_143022_a1b2c3")
    assert valid_session_id("a" * 128)


def test_the_session_meta_is_masked_once_per_session(monkeypatch):
    calls = []
    real = parse_hermes.mask_field
    monkeypatch.setattr(parse_hermes, "mask_field",
                        lambda text, limit: calls.append(text) or real(text, limit))
    metas: dict = {}

    first = parse(row(id=1, title="titre"), metas=metas)
    second = parse(row(id=2, title="titre"), metas=metas)

    assert first.meta is second.meta
    assert len(calls) == 2  # title and folder, once


# -- SQL filters and batches on an invented base (task 4) -----------------------------------


@pytest.fixture
def base(tmp_path):
    made = HermesDb(tmp_path)
    yield made
    made.release()


def read_all(base, sources=("cli",), max_rows=10_000, max_bytes=1 << 30):
    with read_hermes.connect(paths.check_root(base.path, "hermes")) as conn:
        rows, exhausted = read_hermes.fetch(
            conn, read_hermes.forward_sql(len(sources)), (0, 1 << 40, *sources, max_rows),
            max_rows, max_bytes)
    return rows, exhausted


def contents(base, **kwargs) -> list[bytes]:
    return [r[4] for r in read_all(base, **kwargs)[0]]


@pytest.mark.parametrize("source", ["acp", "kanban", "cron", "oneshot", "telegram"])
def test_only_cli_sessions_are_read(base, source):
    base.message(base.session("cli"), content="lu")
    base.message(base.session(source), content="jamais")

    assert contents(base) == [b"lu"]


def test_chat_types_dm_empty_and_null_are_read_group_is_not(base):
    for kind in (None, "", "dm", "group"):
        base.message(base.session(chat_type=kind), content=f"type {kind}")

    assert contents(base) == [b"type None", b"type ", b"type dm"]


@pytest.mark.parametrize("flag", ["archived", "auto_archived", "hidden"])
def test_archived_or_hidden_sessions_are_not_read(base, flag):
    base.message(base.session(), content="lu")
    base.message(base.session(**{flag: 1}), content="jamais")

    assert contents(base) == [b"lu"]


def test_only_user_and_assistant_rows_are_read(base):
    session = base.session()
    for role in ("user", "assistant", "tool", "session_meta", "system"):
        base.message(session, role, content=role)

    assert contents(base) == [b"user", b"assistant"]


def test_display_kinds_other_than_empty_are_skipped(base):
    session = base.session()
    for kind in (None, "", "hidden", "failed_turn", "internal_notification", "steer",
                 "process_complete"):
        base.message(session, content=f"k {kind}", display_kind=kind)

    assert contents(base) == [b"k None", b"k "]


def test_compression_summaries_are_skipped(base):
    session = base.session()
    base.message(session, content="lu", summary=0)
    base.message(session, content="résumé", summary=1)

    assert contents(base) == [b"lu"]


def test_replaced_rows_are_skipped_compacted_ones_kept(base):
    session = base.session()
    for active, compacted in ((1, 0), (0, 1), (0, 0), (1, 1)):
        base.message(session, content=f"{active}{compacted}", active=active,
                     compacted=compacted)

    assert contents(base) == [b"10", b"01", b"11"]


def test_null_empty_and_blob_contents_are_skipped_non_utf8_is_read(base):
    session = base.session()
    base.message(session, content=None)
    base.message(session, content="")
    base.message(session, content=b"\x01\x02")  # a BLOB
    base.message(session, content_hex="ff")
    base.message(session, content="lu")

    rows = read_all(base)[0]

    assert [r[4] for r in rows] == [b"\xff", b"lu"]
    got = [parse(r).reason for r in rows]
    assert got == ["utf8", None]


def test_a_long_content_is_read_up_to_65536_characters(base):
    base.message(base.session(), content="é" * 70_000)

    (content,) = contents(base)

    assert content.decode("utf-8") == "é" * 65_536


def test_the_trap_columns_are_never_selected(base):
    sql = read_hermes.forward_sql(1) + read_hermes.catch_up_sql(1)
    for column in ("system_prompt", "model_config", "api_content", "reasoning", "*"):
        assert column not in sql


def test_fetch_stops_at_max_rows_without_claiming_the_end(base):
    session = base.session()
    for i in range(5):
        base.message(session, content=f"m{i}")

    rows, exhausted = read_all(base, max_rows=3)
    assert (len(rows), exhausted) == (3, False)

    rows, exhausted = read_all(base, max_rows=5)
    assert (len(rows), exhausted) == (5, False)  # the bound stopped it, not the query

    rows, exhausted = read_all(base, max_rows=6)
    assert (len(rows), exhausted) == (5, True)


def test_fetch_stops_once_the_bytes_read_reach_the_bound(base):
    session = base.session()
    for _ in range(5):
        base.message(session, content="x" * 100)

    rows, exhausted = read_all(base, max_bytes=250)

    assert (len(rows), exhausted) == (3, False)


def test_the_window_start_and_horizon(base):
    old = base.message(base.session("cli"), content="vieux", at=AT - timedelta(days=40))
    base.message(base.session("acp"), content="récent ailleurs", at=AT)
    recent = base.message(base.session("cli"), content="récent", at=AT)
    with read_hermes.connect(paths.check_root(base.path, "hermes")) as conn:
        assert read_hermes.max_id(conn) == recent
        assert read_hermes.window_start_id(conn, ("cli",), (AT - timedelta(days=1))
                                           .timestamp()) == recent
        assert read_hermes.window_start_id(conn, ("cli",), (AT - timedelta(days=50))
                                           .timestamp()) == old
        assert read_hermes.window_start_id(conn, ("cli",), (AT + timedelta(days=1))
                                           .timestamp()) is None


def test_an_empty_table_has_a_zero_horizon(base):
    with read_hermes.connect(paths.check_root(base.path, "hermes")) as conn:
        assert read_hermes.max_id(conn) == 0
        assert read_hermes.window_start_id(conn, ("cli",), 0.0) is None


def test_present_sessions_are_the_kept_ones_with_valid_ascii_ids(base):
    kept = base.session()
    base.session(hidden=1)
    base.session("acp")
    base.session(chat_type="group")
    base.session(session_id="Majuscules")
    base.session(session_id="café")
    with read_hermes.connect(paths.check_root(base.path, "hermes")) as conn:
        found = read_hermes.present_sessions(conn, ("cli",), valid_session_id)

    assert found == {kept}
