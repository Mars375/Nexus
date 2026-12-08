"""`hermes gateway attach --json` (plan lot 2 PR 3a, G2 to G6; cases A1 to A14).

No test starts the real `hermes`: the fake is `fake-gateway-cli` (`gateway_support`). The
spies on `Popen` and `subprocess.run` start nothing at all.
"""

import json
import logging
import os
import subprocess
import sys
import time

import pytest
from chats_support import chat_settings, marker
from gateway_support import (
    HOME,
    PROTOCOL,
    answer,
    calls,
    child_pid,
    kill_pid,
    make_fake_gateway,
    payload,
    ready,
    set_answers,
    ticket,
)
from process_support import alive, wait_until

from nexus.adapters import codex_process
from nexus.chats import gateway_cli

WINDOWS = sys.platform == "win32"


class PopenSpy:
    """Records the arguments of each `Popen` and starts nothing."""

    def __init__(self):
        self.calls: list[tuple[list, dict]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        raise OSError("spy: nothing started")


@pytest.fixture
def popen_spy(monkeypatch):
    spy = PopenSpy()
    monkeypatch.setattr(subprocess, "Popen", spy)
    return spy


def spawn_flags(spy: PopenSpy, **options) -> dict:
    with pytest.raises(OSError):
        codex_process.spawn(["fake-gateway-cli"], ".", {}, **options)
    [(_argv, kwargs)] = spy.calls
    return kwargs


def test_spawn_hides_the_window_on_request(popen_spy):
    kwargs = spawn_flags(popen_spy, hide_window=True)
    if WINDOWS:
        expected = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        assert kwargs["creationflags"] == expected
    else:
        assert kwargs["start_new_session"] is True and "creationflags" not in kwargs


def test_spawn_keeps_its_flags_by_default(popen_spy):
    kwargs = spawn_flags(popen_spy)
    if WINDOWS:
        assert kwargs["creationflags"] == subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert kwargs["start_new_session"] is True and "creationflags" not in kwargs


class Exited:
    pid = 4242

    def wait(self, timeout=None):
        return 0


@pytest.mark.skipif(not WINDOWS, reason="taskkill is Windows only")
def test_kill_tree_opens_no_window(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert codex_process.kill_tree(Exited()) is True
    [(argv, kwargs)] = seen
    assert argv[0] == "taskkill"
    assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW


# --- attach (A1 to A13) -------------------------------------------------------------------------


@pytest.fixture
def fake(tmp_path):
    return make_fake_gateway(tmp_path / "fake")


@pytest.fixture
def settings(tmp_path, fake):
    made = chat_settings(tmp_path, hermes_bin=str(fake))
    made.data_dir.mkdir(parents=True)
    return made


def refused(settings) -> gateway_cli.GatewayError:
    with pytest.raises(gateway_cli.GatewayError) as caught:
        gateway_cli.attach(settings)
    return caught.value


def code_of(settings, fake, *answers) -> str:
    set_answers(fake.parent, *answers)
    return refused(settings).code


def test_attach_argv_is_exact(settings, fake):
    set_answers(fake.parent, ready(ticket()))
    gateway_cli.attach(settings)
    [call] = calls(fake)
    assert call["argv"] == ["gateway", "attach", "--json"]


def test_attach_env_is_filtered(settings, fake, monkeypatch, tmp_path):
    for name in ("NEXUS_DATA_DIR", "NEXUS_TOKEN", "HERMES_PROFILE", "HERMES_KANBAN_BOARD"):
        monkeypatch.setenv(name, "zq-seme")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    set_answers(fake.parent, ready(ticket()))
    gateway_cli.attach(settings)
    [call] = calls(fake)
    names = {name.upper() for name in call["env"]}
    assert not {n for n in names if n.startswith("NEXUS_")}
    assert not names & {"HERMES_PROFILE", "HERMES_KANBAN_BOARD"}
    assert call["home"] == str(tmp_path / "home")
    assert (call["utf8"], call["io"]) == ("1", "utf-8")


def test_attach_opens_no_window(settings, popen_spy):
    assert refused(settings).code == "gateway_down"  # the spy starts nothing
    [(argv, kwargs)] = popen_spy.calls
    assert argv[1:] == ["gateway", "attach", "--json"]
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stderr"] == subprocess.DEVNULL
    if WINDOWS:  # in a job: started suspended, resumed once assigned; never DETACHED_PROCESS
        expected = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        assert kwargs["creationflags"] & expected == expected
        assert not kwargs["creationflags"] & subprocess.DETACHED_PROCESS
    else:
        assert kwargs["start_new_session"] is True


@pytest.mark.parametrize(("exit_code", "code"), [
    (3, "gateway_incompatible"), (4, "gateway_profile"), (5, "gateway_timeout"),
    (6, "gateway_draining"), (7, "gateway_inaccessible"), (1, "gateway_down"),
    (2, "gateway_down"), (255, "gateway_down"),
])
def test_attach_exit_codes_map_to_fixed_codes(settings, fake, exit_code, code):
    # Even a valid output does not count with a non-zero exit.
    assert code_of(settings, fake, answer(payload(ticket()), exit=exit_code)) == code


def descendant_is_stopped(fake) -> None:
    """The descendant the fake started is gone; killed here if the assertion fails."""
    pid = child_pid(fake)
    assert pid is not None, "the fake started no descendant"
    try:
        wait_until(lambda: not alive(pid), "the descendant is stopped", timeout=10)
    finally:
        if alive(pid):
            kill_pid(pid)


def test_attach_timeout_kills_the_tree(settings, fake, monkeypatch):
    monkeypatch.setattr(gateway_cli, "ATTACH_SECONDS", 2.0)
    assert code_of(settings, fake, answer(hang=True, child=True)) == "gateway_down"
    [call] = calls(fake)
    wait_until(lambda: not alive(call["pid"]), "the fake attach is stopped", timeout=10)
    descendant_is_stopped(fake)


def test_attach_stops_a_descendant_left_behind(settings, fake):
    # The launcher exits, a descendant still holds stdout: the check reads, then stops it.
    set_answers(fake.parent, answer(payload(ticket()), child=True))
    assert gateway_cli.attach(settings).protocols[0] == PROTOCOL
    descendant_is_stopped(fake)


def test_attach_output_too_big_stops_at_once(settings, fake, monkeypatch):
    monkeypatch.setattr(gateway_cli, "ATTACH_SECONDS", 15.0)
    started = time.monotonic()
    assert code_of(settings, fake, answer(flood=True, child=True)) == "gateway_incompatible"
    assert time.monotonic() - started < 10
    descendant_is_stopped(fake)


def test_attach_runs_the_binary_by_its_absolute_path(tmp_path, fake, popen_spy, monkeypatch):
    monkeypatch.chdir(fake.parent.parent)
    relative = os.path.join(fake.parent.name, fake.name)
    settings = chat_settings(tmp_path, hermes_bin=relative)
    assert refused(settings).code == "gateway_down"  # the spy starts nothing
    [(argv, _kwargs)] = popen_spy.calls
    assert os.path.isabs(argv[0]) and os.path.samefile(argv[0], fake)


@pytest.mark.parametrize(("stdout", "code"), [
    ("{pas du json", "gateway_incompatible"),
    ("[]", "gateway_incompatible"),
    ('{"state": NaN}', "gateway_incompatible"),
    ('{"state": Infinity}', "gateway_incompatible"),
    ("", "gateway_incompatible"),
    ("[" * 30000 + "]" * 30000, "gateway_incompatible"),
    (json.dumps(payload("tk" + "a" * 32, pad="x" * (70 * 1024))), "gateway_incompatible"),
    (json.dumps(payload("tk" + "a" * 32)) + "{}", "gateway_incompatible"),
    (json.dumps(payload("tk" + "a" * 32, state="starting")), "gateway_inaccessible"),
    (json.dumps(payload("tk" + "a" * 32, ticket="")), "gateway_inaccessible"),
    (json.dumps(payload("tk" + "a" * 32, ticket=5)), "gateway_inaccessible"),
    (json.dumps({k: v for k, v in payload("tk" + "a" * 32).items() if k != "ticket"}),
     "gateway_inaccessible"),
], ids=["invalid", "array", "nan", "infinity", "empty", "deep", "too-big", "two-objects",
        "not-ready", "empty-ticket", "number-ticket", "no-ticket"])
def test_attach_unusable_output(settings, fake, stdout, code):
    assert code_of(settings, fake, answer(stdout)) == code


LOCAL = ["ws://127.0.0.1:47011/api/ws", "ws://[::1]:1/api/ws", "ws://localhost:65535/api/ws",
         "ws://LOCALHOST:47011/api/ws", "ws://127.0.0.1:047011/api/ws"]
NOT_LOCAL = [
    "ws://0.0.0.0:47011/api/ws", "ws://192.168.1.2:47011/api/ws", "ws://example.org:47011/api/ws",
    "wss://127.0.0.1:47011/api/ws", "http://127.0.0.1:47011/api/ws", "ws://127.0.0.1:47011/ws",
    "ws://127.0.0.1:47011/api/ws?t=1", "ws://127.0.0.1:47011/api/ws?",
    "ws://127.0.0.1:47011/api/ws#x", "ws://127.0.0.1:47011/api/ws#",
    "ws://u@127.0.0.1:47011/api/ws", "ws://u:p@127.0.0.1:47011/api/ws", "ws://[::1/api/ws",
    "ws://127.0.0.1/api/ws", "ws://127.0.0.1:0/api/ws", "ws://127.0.0.1:65536/api/ws",
    " ws://127.0.0.1:47011/api/ws", "ws://127.0.0.1:47011/api/\tws", "ws://127.0.0.1:47011/api/ws/",
    "ws://127.0.0.1:47011", 47011, None,
]


@pytest.mark.parametrize("url", LOCAL)
def test_attach_local_url_is_admitted(settings, fake, url):
    set_answers(fake.parent, ready(ticket(), url=url))
    assert gateway_cli.attach(settings).url == url


@pytest.mark.parametrize("url", NOT_LOCAL)
def test_attach_url_must_be_local(settings, fake, url):
    assert code_of(settings, fake, ready(ticket(), url=url)) == "gateway_not_local"


@pytest.mark.parametrize("changes", [
    {"protocol": "hermes-gateway-v2"}, {"protocol": None},
    {"protocols": ["autre-v1", "tkabc"]}, {"protocols": []}, {"protocols": "hermes-gateway-v1"},
    {"protocols": [PROTOCOL, "a", "b", "c", "d"]}, {"protocols": [PROTOCOL, "tk abc"]},
    {"protocols": [PROTOCOL, "tk,abc"]}, {"protocols": [PROTOCOL, ""]},
    {"protocols": [PROTOCOL, 5]},
], ids=["other", "none", "missing-v1", "empty", "text", "five", "space", "comma", "blank",
        "number"])
def test_attach_protocol_rules(settings, fake, changes):
    assert code_of(settings, fake, ready(ticket(), **changes)) == "gateway_incompatible"


def test_attach_ticket_must_be_among_the_protocols(settings, fake):
    value = ticket()
    set_answers(fake.parent, ready(value, protocols=[PROTOCOL]))
    error = refused(settings)
    assert error.code == "gateway_incompatible"
    assert not leaks(str(error) + repr(error), value)


def test_attach_keeps_the_protocols_for_the_connection(settings, fake):
    value = ticket()
    set_answers(fake.parent, ready(value))
    assert gateway_cli.attach(settings).protocols == (PROTOCOL, value)


@pytest.mark.parametrize(("changes", "code"), [
    ({"client_code_sha": "autre5ha"}, "gateway_outdated"),
    ({"endpoint": {"code_sha": "autre5ha"}}, "gateway_outdated"),
    ({"client_code_sha": ""}, "gateway_incompatible"),
    ({"client_code_sha": None}, "gateway_incompatible"),
    ({"endpoint": {"code_sha": ""}}, "gateway_incompatible"),
    ({"endpoint": {"code_sha": 7}}, "gateway_incompatible"),
    ({"endpoint": None}, "gateway_incompatible"),
])
def test_attach_code_sha(settings, fake, changes, code):
    assert code_of(settings, fake, ready(ticket(), **changes)) == code


ADMITTED_PROFILES = [HOME, "/home/x/.hermes", "/home/x/.hermes/", "default",
                     r"D:\profiles-x\hermes", "/srv/profiles"]
REFUSED_PROFILES = [HOME + r"\profiles\work", "/home/x/.hermes/Profiles/work/",
                    "/home/x/.hermes/profiles/default", "work", "", "  ", 5, None]


@pytest.mark.parametrize("profile_id", ADMITTED_PROFILES)
def test_attach_profile_default_admitted(settings, fake, profile_id):
    set_answers(fake.parent, ready(ticket(), endpoint={"profile_id": profile_id}))
    assert gateway_cli.attach(settings).profile_id == profile_id


@pytest.mark.parametrize("profile_id", REFUSED_PROFILES)
def test_attach_profile_default_only(settings, fake, profile_id):
    answer_ = ready(ticket(), endpoint={"profile_id": profile_id})
    assert code_of(settings, fake, answer_) == "gateway_profile"


def test_attach_refuses_a_configured_profile_without_a_process(tmp_path, fake, popen_spy):
    other = chat_settings(tmp_path, hermes_bin=str(fake), hermes_profile="work")
    assert refused(other).code == "gateway_profile"
    assert popen_spy.calls == []


@pytest.mark.parametrize("binary", ["absent", None])
def test_attach_without_binary_spawns_nothing(tmp_path, popen_spy, binary):
    missing = None if binary is None else str(tmp_path / "pas-de-hermes")
    assert refused(chat_settings(tmp_path, hermes_bin=missing)).code == "hermes_bin_missing"
    assert popen_spy.calls == []


SCENARIOS = [
    *[{"exit": n} for n in (3, 4, 5, 6, 7, 1)],
    {"stdout": "{pas du json"}, {"state": "starting"}, {"protocol": "x"},
    {"url": "ws://192.168.1.2:47011/api/ws"}, {"client_code_sha": "autre5ha"},
    {"client_code_sha": ""}, {"endpoint": {"profile_id": "work"}},
    {"pad": "x" * (70 * 1024)},
]


def scenario_answer(value: str, scenario: dict) -> dict:
    scenario = dict(scenario)
    if "stdout" in scenario:  # an unreadable output that still carries the ticket
        return answer(scenario["stdout"] + value)
    exit_code = scenario.pop("exit", 0)
    return answer(payload(value, **scenario), exit=exit_code)


def leaks(text: str, value: str) -> bool:
    return value in text or value[2:] in text


def test_attach_ticket_never_leaks(settings, fake, caplog):
    caplog.set_level(logging.DEBUG)
    value = ticket()
    for scenario in SCENARIOS:
        set_answers(fake.parent, scenario_answer(value, scenario))
        error = refused(settings)
        assert error.__cause__ is None and error.__context__ is None, scenario
        assert not leaks(str(error) + repr(error) + repr(error.args), value), scenario
        assert str(error) == error.code
    set_answers(fake.parent, ready(value))
    attached = gateway_cli.attach(settings)
    for shown in (repr(attached), str(attached)):
        assert not leaks(shown, value)
        assert "ws://" not in shown and "47011" not in shown and "hermes" not in shown.lower()
    assert not leaks(caplog.text, value)


def test_attach_stderr_is_never_read(settings, fake, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    mark = marker()
    for exit_code in (0, 3, 1):
        set_answers(fake.parent, answer(payload(ticket()), exit=exit_code, stderr=mark))
        try:
            gateway_cli.attach(settings)
        except gateway_cli.GatewayError as error:
            assert mark not in str(error) + repr(error)
    out, err = capfd.readouterr()
    assert mark not in caplog.text + out + err


def test_gateway_error_takes_only_a_fixed_code():
    with pytest.raises(ValueError):
        gateway_cli.GatewayError("tk" + "a" * 32)
