"""A cancel that keeps failing is logged once per state change, then at DEBUG (#200).

The run stays open while the stop is not confirmed (fail-closed): only the noise changes.
"""

import logging

import pytest
from runs_support import FakeAdapter, dispatch, events_of, make_task, register, tick

from nexus.adapters.claude_code import ClaudeCodeAdapter
from nexus.adapters.codex import CodexAdapter
from nexus.models import Run

PATTERN = "<NEXUS_DATA_DIR>/worktrees/.stopped/nx-run-1"


class ScriptedCancel(FakeAdapter):
    """`cancel` raises the next exception of `failures`, then succeeds once they run out."""

    def __init__(self, failures) -> None:
        super().__init__()
        self.failures = list(failures)

    def cancel(self, run) -> None:
        if self.failures:
            raise self.failures.pop(0)
        super().cancel(run)


def unconfirmed():
    from nexus.adapters.base import StopUnconfirmed

    return StopUnconfirmed("worktrees/.stopped")


def status(client, run_id=1) -> str:
    with client.app.state.sessionmaker() as session:
        return session.get(Run, run_id).status


def launched_and_cancelled(client, task=None, *, lost=False, **fields) -> str:
    """A run the executor may hold (a reference is known), with a cancel requested."""
    task = task or make_task(client)
    res = dispatch(client, task, client_key=f"k-{task}", **fields)
    ref = res.json()["id"]
    run_id = int(ref.removeprefix("nx-run-"))
    with client.app.state.sessionmaker() as session:
        run = session.get(Run, run_id)
        run.external_ref = f"ext-{run_id}"
        if lost:
            run.status = "unknown"
        session.commit()
    assert client.post(f"/api/runs/{ref}/cancel").status_code == 200
    return task


def cancel_records(caplog):
    return [(r.levelno, r.getMessage()) for r in caplog.records
            if r.getMessage().startswith("annulation de")]


@pytest.fixture
def logs(caplog):
    caplog.set_level(logging.DEBUG, logger="nexus.runs")
    return caplog


def test_the_same_failure_is_warned_once_then_logged_at_debug(client, logs):
    adapter = register(client)
    task = launched_and_cancelled(client)
    adapter.fail_cancel = True

    for _ in range(3):
        tick(client)

    got = cancel_records(logs)
    assert [level for level, _ in got] == [logging.WARNING, logging.DEBUG, logging.DEBUG]
    assert all(message == "annulation de nx-run-1 : RuntimeError" for _, message in got)
    assert "cancel failed" not in logs.text  # the exception's own text is never logged
    assert status(client) == "dispatched" and events_of(client, task) == []


def test_a_new_kind_of_failure_is_warned_again(client, logs):
    register(client, adapter=ScriptedCancel(
        [unconfirmed(), unconfirmed(), OSError("x"), unconfirmed()]))
    launched_and_cancelled(client)

    for _ in range(4):
        tick(client)

    assert [level for level, _ in cancel_records(logs)] == [
        logging.WARNING, logging.DEBUG, logging.WARNING, logging.WARNING]
    assert "OSError" in cancel_records(logs)[2][1]


def test_each_run_is_warned_on_its_own(client, logs):
    adapter = register(client)
    register(client, "hermes", adapter)  # one active run per executor
    launched_and_cancelled(client)
    launched_and_cancelled(client, executor="hermes", agent="helios")
    adapter.fail_cancel = True

    tick(client)
    tick(client)

    got = cancel_records(logs)
    assert [m for level, m in got if level == logging.WARNING] == [
        "annulation de nx-run-1 : RuntimeError", "annulation de nx-run-2 : RuntimeError"]
    assert len(got) == 4


def test_a_cancel_that_succeeds_clears_what_was_warned(client, logs):
    adapter = register(client)
    launched_and_cancelled(client)
    adapter.fail_cancel = True
    tick(client)
    adapter.fail_cancel = False

    tick(client)

    assert status(client) == "cancelled"
    assert len(client.app.state.adapters.cancel_warnings) == 0


def test_a_run_that_leaves_the_cancel_path_is_forgotten(client, logs):
    adapter = register(client)
    launched_and_cancelled(client)
    adapter.fail_cancel = True
    tick(client)
    with client.app.state.sessionmaker() as session:  # closed elsewhere (a human, a migration)
        session.get(Run, 1).status = "failed"
        session.commit()

    tick(client)

    assert len(client.app.state.adapters.cancel_warnings) == 0


@pytest.mark.parametrize("adapter_class", [CodexAdapter, ClaudeCodeAdapter])
def test_an_unconfirmed_stop_after_a_restart_says_what_to_do(
    client, logs, tmp_path, adapter_class
):
    register(client)
    launched_and_cancelled(client, lost=True)
    data = tmp_path / "data"
    client.app.state.adapters.register("codex", adapter_class("bin", [], data))  # no job known

    for _ in range(3):
        tick(client)

    got = cancel_records(logs)
    assert [level for level, _ in got] == [logging.WARNING, logging.DEBUG, logging.DEBUG]
    message = got[0][1]
    assert PATTERN in message and "à la main" in message
    assert str(data.resolve()) not in logs.text and "inconnu depuis" not in logs.text
    assert status(client) == "unknown"  # fail-closed: no cancel without a confirmed stop

    marker = data.resolve() / PATTERN.removeprefix("<NEXUS_DATA_DIR>/")
    marker.parent.mkdir(parents=True)
    marker.touch()
    tick(client)

    assert status(client) == "cancelled"
    assert len(client.app.state.adapters.cancel_warnings) == 0


@pytest.mark.parametrize("adapter_class", [CodexAdapter, ClaudeCodeAdapter])
def test_the_adapters_raise_a_typed_unconfirmed_stop(tmp_path, adapter_class):
    from nexus.adapters.base import RunInfo, StopUnconfirmed

    run = RunInfo(
        run_id=1, ref="nx-run-1", task="nx-task-1", executor="codex", agent="codex",
        brief="b", workdir=None, external_ref="ext-1", status="unknown", native_status=None,
        watch_cursor=None, version=1)
    adapter = adapter_class("bin", [], tmp_path)

    with pytest.raises(StopUnconfirmed, match="inconnu") as raised:
        adapter.cancel(run)

    assert raised.value.marker == "worktrees/.stopped"
    assert isinstance(raised.value, RuntimeError)  # callers that catch RuntimeError still do
