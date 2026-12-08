"""`hermes gateway attach --json` (plan lot 2 PR 3a, G2 to G6; cases A1 to A14).

No test starts the real `hermes`: the fake is `fake-gateway-cli` (`gateway_support`). The
spies on `Popen` and `subprocess.run` start nothing at all.
"""

import subprocess
import sys

import pytest

from nexus.adapters import codex_process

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
