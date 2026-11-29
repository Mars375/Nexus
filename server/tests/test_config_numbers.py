"""Numeric settings (#208): strict ASCII parsing and fixed messages that name only the variable.

A mispasted value can be a secret, so no message, and no chained exception in the traceback,
ever repeats it (ADR-006). The refusal is proven by equality where a substring test could
collide with the bounds (`0` is in `65535`).
"""

import traceback

import pytest

from nexus.config import Settings

# Every numeric setting: variable -> (field, default).
NUMERIC = {
    "NEXUS_BACKUP_KEEP": ("backup_keep", 14),
    "NEXUS_BACKUP_INTERVAL_HOURS": ("backup_interval_hours", 24.0),
    "NEXUS_PORT": ("port", 8765),
    "NEXUS_NODES_REFRESH_SECONDS": ("nodes_refresh_seconds", 60.0),
    "NEXUS_RUN_MAX_MINUTES": ("run_max_minutes", 60.0),
    "NEXUS_CONV_POLL_SECONDS": ("conv_poll_seconds", 60),
    "NEXUS_CONV_SINCE_DAYS": ("conv_since_days", 31),
    "NEXUS_CONV_RETENTION_DAYS": ("conv_retention_days", 31),
}
LEGACY_FLOATS = ("NEXUS_BACKUP_INTERVAL_HOURS", "NEXUS_NODES_REFRESH_SECONDS",
                 "NEXUS_RUN_MAX_MINUTES")
CONVERSATIONS = tuple(name for name in NUMERIC if name.startswith("NEXUS_CONV_"))
LEGACY = tuple(name for name in NUMERIC if name not in CONVERSATIONS)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path))
    for name in NUMERIC:
        monkeypatch.delenv(name, raising=False)


def env_error(monkeypatch, name: str, value: str) -> ValueError:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError) as exc:
        Settings.from_env()
    return exc.value


def direct_error(tmp_path, field: str, value) -> str:
    with pytest.raises(ValueError) as exc:
        Settings(data_dir=tmp_path, **{field: value})
    return str(exc.value)


@pytest.mark.parametrize("name", list(NUMERIC))
def test_a_secret_pasted_in_a_numeric_setting_is_never_repeated(monkeypatch, name):
    secret = "ghp_" + "A" * 36

    error = env_error(monkeypatch, name, secret)

    assert name in str(error)
    assert secret not in str(error)
    assert secret not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize("name", list(NUMERIC))
def test_every_bad_text_gives_the_same_message(monkeypatch, name):
    values = ("abc", "1e3", "1_000", "+31", "٣١", "-4", "inf", "nan", "1.", ".5", "0x10")

    messages = {str(env_error(monkeypatch, name, value)) for value in values}

    assert len(messages) == 1
    assert name in messages.pop()


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("backup_keep", (0, -3)),
        ("port", (0, 65536)),
        ("backup_interval_hours", (0, -1.5)),
        ("nodes_refresh_seconds", (0, -5)),
        ("run_max_minutes", (0, -2.5)),
    ],
)
def test_an_out_of_range_value_is_not_repeated(tmp_path, field, bad):
    first, second = (direct_error(tmp_path, field, value) for value in bad)

    assert first == second
    assert "reçu" not in first


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("NEXUS_BACKUP_KEEP", "1", 1),
        ("NEXUS_BACKUP_KEEP", " 7 ", 7),
        ("NEXUS_PORT", "1", 1),
        ("NEXUS_PORT", "65535", 65535),
        ("NEXUS_BACKUP_INTERVAL_HOURS", "0.5", 0.5),
        ("NEXUS_BACKUP_INTERVAL_HOURS", "48", 48.0),
        ("NEXUS_NODES_REFRESH_SECONDS", " 2.25 ", 2.25),
        ("NEXUS_RUN_MAX_MINUTES", "5", 5.0),
        ("NEXUS_CONV_POLL_SECONDS", "10", 10),
        ("NEXUS_CONV_RETENTION_DAYS", "3650", 3650),
    ],
)
def test_valid_values_are_read(monkeypatch, name, text, expected):
    monkeypatch.setenv(name, text)

    value = getattr(Settings.from_env(), NUMERIC[name][0])

    assert value == expected
    assert type(value) is type(expected)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("NEXUS_BACKUP_KEEP", "0"),
        ("NEXUS_PORT", "0"),
        ("NEXUS_PORT", "65536"),
        ("NEXUS_BACKUP_INTERVAL_HOURS", "0"),
        ("NEXUS_NODES_REFRESH_SECONDS", "0.0"),
        ("NEXUS_RUN_MAX_MINUTES", "0"),
    ],
)
def test_bounds_are_unchanged(monkeypatch, name, text):
    assert name in str(env_error(monkeypatch, name, text))


@pytest.mark.parametrize("name", LEGACY)
@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_value_still_stops_the_start(monkeypatch, name, text):
    message = str(env_error(monkeypatch, name, text))

    assert name in message
    assert message == str(env_error(monkeypatch, name, "abc"))


@pytest.mark.parametrize("name", CONVERSATIONS)
@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_conversation_value_means_the_default(monkeypatch, name, text):
    field, default = NUMERIC[name]
    monkeypatch.setenv(name, text)

    assert getattr(Settings.from_env(), field) == default


@pytest.mark.parametrize("name", list(NUMERIC))
def test_an_absent_value_means_the_default(name):
    field, default = NUMERIC[name]

    assert getattr(Settings.from_env(), field) == default


@pytest.mark.parametrize("name", LEGACY_FLOATS)
def test_a_float_setting_still_admits_an_int_by_construction(tmp_path, name):
    field = NUMERIC[name][0]

    assert getattr(Settings(data_dir=tmp_path, **{field: 3}), field) == 3


@pytest.mark.parametrize("field", [NUMERIC[name][0] for name in NUMERIC])
def test_a_bool_is_not_a_number(tmp_path, field):
    assert direct_error(tmp_path, field, True)
