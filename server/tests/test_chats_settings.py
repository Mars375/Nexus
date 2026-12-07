"""Settings of the native chat channel (ADR-027, M12, M13): off by default, strict values, fixed
messages that never repeat what was received."""

import dataclasses
import os

import pytest

from nexus.chats.settings import ChatSettings, gateway_enabled
from nexus.config import Settings

GATEWAY = "NEXUS_CHAT_HERMES_GATEWAY"
REPLY = "NEXUS_CHAT_REPLY_MAX_MINUTES"
GATEWAY_MESSAGE = "NEXUS_CHAT_HERMES_GATEWAY : 0 ou 1 attendu"
REPLY_MESSAGE = "NEXUS_CHAT_REPLY_MAX_MINUTES : un entier de 1 à 240 est attendu"


def secret() -> str:
    return "ghp_" + "A" * 36


def refused(environ: dict[str, str], message: str) -> None:
    """The fixed message only: no received value in it, nor in a cause or a context."""
    with pytest.raises(ValueError) as exc:
        ChatSettings.from_env(environ)
    assert str(exc.value) == message
    assert exc.value.__cause__ is None and exc.value.__context__ is None


def test_without_variables_the_channel_is_off(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    for chats in (ChatSettings(), Settings(data_dir=tmp_path).chats,
                  Settings.from_env().chats, ChatSettings.from_env({})):
        assert chats == ChatSettings(hermes_gateway=False, reply_max_minutes=30)


@pytest.mark.parametrize(("raw", "expected"), [
    ("1", True), (" 1 ", True), ("0", False), ("", False), ("   ", False),
])
def test_the_gateway_switch_reads_0_or_1(raw, expected):
    assert ChatSettings.from_env({GATEWAY: raw}).hermes_gateway is expected


@pytest.mark.parametrize("raw", [
    "true", "yes", "on", "01", "2", "-1", "1.0", "\uff11", secret(),
])
def test_any_other_gateway_value_is_refused_without_repeating_it(raw):
    refused({GATEWAY: raw}, GATEWAY_MESSAGE)


@pytest.mark.parametrize(("raw", "expected"), [
    ("1", 1), ("240", 240), (" 30 ", 30), ("", 30), ("  ", 30),
])
def test_the_reply_bound_reads_an_ascii_integer(raw, expected):
    assert ChatSettings.from_env({REPLY: raw}).reply_max_minutes == expected


def test_an_absent_reply_bound_is_30():
    assert ChatSettings.from_env({}).reply_max_minutes == 30


@pytest.mark.parametrize("raw", [
    "0", "241", "9999999999", "1_0", "+5", "1e2", "5.0", "\u0663", secret(),
])
def test_any_other_reply_bound_is_refused_without_repeating_it(raw):
    refused({REPLY: raw}, REPLY_MESSAGE)


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"reply_max_minutes": True}, REPLY_MESSAGE),
    ({"reply_max_minutes": 0}, REPLY_MESSAGE),
    ({"reply_max_minutes": 241}, REPLY_MESSAGE),
    ({"reply_max_minutes": "30"}, REPLY_MESSAGE),
    ({"reply_max_minutes": 30.0}, REPLY_MESSAGE),
    ({"hermes_gateway": 1}, GATEWAY_MESSAGE),
    ({"hermes_gateway": "1"}, GATEWAY_MESSAGE),
    ({"hermes_gateway": None}, GATEWAY_MESSAGE),
])
def test_a_direct_construction_is_checked_too(kwargs, message):
    with pytest.raises(ValueError) as exc:
        ChatSettings(**kwargs)
    assert str(exc.value) == message


def test_settings_from_env_reads_the_chat_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(GATEWAY, "1")
    monkeypatch.setenv(REPLY, "45")
    assert Settings.from_env().chats == ChatSettings(hermes_gateway=True, reply_max_minutes=45)

    monkeypatch.setenv(GATEWAY, "oui")
    with pytest.raises(ValueError, match=f"^{GATEWAY_MESSAGE}$"):
        Settings.from_env()


@pytest.mark.parametrize(("switch", "binary", "expected"), [
    (True, "C:/outils/hermes.exe", True),
    (True, None, False),
    (False, "C:/outils/hermes.exe", False),
    (False, None, False),
])
def test_the_channel_needs_the_switch_and_the_binary(tmp_path, switch, binary, expected):
    settings = Settings(data_dir=tmp_path, hermes_bin=binary,
                        chats=ChatSettings(hermes_gateway=switch))
    assert gateway_enabled(settings) is expected


def test_the_switch_without_a_binary_does_not_refuse_the_start(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(GATEWAY, "1")
    settings = Settings.from_env()
    assert settings.chats.hermes_gateway and not gateway_enabled(settings)


def test_settings_stay_hashable_and_equal(tmp_path):
    first, second = Settings(data_dir=tmp_path), Settings(data_dir=tmp_path)
    assert first == second and hash(first) == hash(second)
    assert hash(ChatSettings()) == hash(ChatSettings())
    assert Settings(data_dir=tmp_path, chats=ChatSettings(reply_max_minutes=5)) != first


def test_replace_keeps_the_chat_settings_and_checks_them(tmp_path):
    settings = Settings(data_dir=tmp_path, chats=ChatSettings(hermes_gateway=True))
    assert dataclasses.replace(settings, conv_claude_root=tmp_path).chats == settings.chats
    on = dataclasses.replace(Settings(data_dir=tmp_path), chats=ChatSettings(hermes_gateway=True))
    assert on.chats.hermes_gateway
    with pytest.raises(ValueError, match=f"^{REPLY_MESSAGE}$"):
        dataclasses.replace(settings.chats, reply_max_minutes=0)


@pytest.mark.parametrize("step", ["set", "check"])
def test_the_shell_never_leaks_the_chat_variables_into_a_test(step, monkeypatch):
    # The autouse fixture of conftest clears both: what one test sets never reaches the next.
    if step == "set":
        monkeypatch.setenv(GATEWAY, "1")
        monkeypatch.setenv(REPLY, "5")
    else:
        assert GATEWAY not in os.environ and REPLY not in os.environ

