"""The cursor plan of Hermes `state.db` (plan PR 6 §5, P10, P11): pure, one row of cursor."""

import hashlib
from types import SimpleNamespace

import pytest

from nexus.conversations.hermes_rules import HermesPlan, plan_hermes, sources_digest

DIGEST = sources_digest(("cli",))
FILE = "1:2"


def cursor(last_row_id=100, window_from_id=50, file_id=FILE, digest=DIGEST):
    return SimpleNamespace(last_row_id=last_row_id, window_from_id=window_from_id,
                           file_id=file_id, head_sha256=digest)


def plan(kept, *, start_id=60, max_id=120, file_id=FILE, digest=DIGEST) -> HermesPlan:
    return plan_hermes(kept, file_id=file_id, digest=digest, start_id=start_id, max_id=max_id)


def test_the_digest_names_the_sorted_list_and_a_version():
    expected = hashlib.sha256(b"hermes-sources-v1:acp,cli").hexdigest()

    assert sources_digest(("cli", "acp")) == sources_digest(("acp", "cli")) == expected


def test_a_first_start_with_an_empty_window_reads_nothing_old():
    got = plan(None, start_id=None, max_id=500)

    assert got == HermesPlan(after=500, upto=500, window_from=501, catch_up=None, reset=False,
                             behind=False)


def test_a_first_start_reads_forward_from_the_window():
    got = plan(None, start_id=60, max_id=500)

    assert got == HermesPlan(after=59, upto=500, window_from=60, catch_up=None, reset=False,
                             behind=False)


def test_an_empty_table_starts_at_zero():
    got = plan(None, start_id=None, max_id=0)

    assert (got.after, got.upto, got.window_from) == (0, 0, 1)


def test_a_resume_reads_after_the_last_row():
    got = plan(cursor(), start_id=60, max_id=120)

    assert got == HermesPlan(after=100, upto=120, window_from=50, catch_up=None, reset=False,
                             behind=False)


def test_a_wider_window_catches_up_below_the_covered_range():
    got = plan(cursor(window_from_id=50), start_id=20)

    assert got.catch_up == (20, 50)
    assert (got.after, got.window_from) == (100, 50)


def test_a_narrower_window_reads_nothing_again():
    got = plan(cursor(window_from_id=50), start_id=80)

    assert got.catch_up is None and got.window_from == 50


def test_an_empty_window_on_resume_catches_nothing_up():
    assert plan(cursor(), start_id=None).catch_up is None


def test_a_null_window_start_is_taken_after_the_last_row():
    got = plan(cursor(window_from_id=None), start_id=None)

    assert got.window_from == 101


@pytest.mark.parametrize("changed", [{"last_row_id": None}, {"digest": "0" * 64}])
def test_a_missing_last_row_or_another_digest_starts_again_without_reset(changed):
    got = plan(cursor(**changed), start_id=60, max_id=500)

    assert (got.after, got.upto, got.window_from, got.reset) == (59, 500, 60, False)


def test_another_file_id_starts_again_and_resets_the_index():
    got = plan(cursor(file_id="9:9"), start_id=60, max_id=500)

    assert (got.after, got.window_from, got.reset) == (59, 60, True)


def test_ids_behind_the_cursor_keep_it_and_read_nothing_forward():
    got = plan(cursor(last_row_id=100), start_id=None, max_id=80)

    assert (got.after, got.upto, got.behind, got.reset) == (100, 100, True, False)
