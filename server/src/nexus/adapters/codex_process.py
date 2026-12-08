"""Child processes of the Codex adapter: filtered environment, no shell, process-tree kill.

Everything here is bounded: nothing waits without a timeout.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping

# Names (upper case) the child may inherit. Nothing else: no `NEXUS_*`, no key from the shell of
# Loïc (ADR-023, D4). Codex finds its own login through its home directory (`CODEX_HOME`, or
# the user profile): TO BE CONFIRMED on the first real run.
ENV_ALLOW = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "LANG", "LC_ALL", "CODEX_HOME", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE",
})
GROUP_POLL = 0.05  # how often an emptying process group is read again (POSIX)


def child_env(
    environ: Mapping[str, str] | None = None, allow: frozenset[str] = ENV_ALLOW
) -> dict[str, str]:
    source = os.environ if environ is None else environ
    return {k: v for k, v in source.items()
            if k.upper() in allow and not k.upper().startswith("NEXUS_")}


def spawn(
    argv: list[str], cwd: str, env: dict[str, str], *, text: bool = True,
    stderr: int | None = None, contain: bool = False, stdin: int = subprocess.PIPE,
    hide_window: bool = False,
) -> subprocess.Popen:
    """A list of arguments, never a shell. Its own process group so the tree can be killed.

    `text=False` gives bytes pipes (no newline translation); `stderr` defaults to discarded;
    `stdin` defaults to a pipe (the control calls of Codex pass `DEVNULL`).
    `contain=True` (runs of Codex and claude-code, spec #186 §4): under Windows the process starts
    inside a job object (`process_job_win`); under POSIX `kill_tree` also waits until its process
    group is empty. `contain=False` (Hermes) launches exactly as before.
    `hide_window=True` (the `attach` of the chat) adds `CREATE_NO_WINDOW` under Windows: a console
    program started by a server without a console would otherwise open a window. Never
    `DETACHED_PROCESS`, for which Windows Terminal opens one (`process_support.py`).
    """
    options: dict = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | (
            subprocess.CREATE_NO_WINDOW if hide_window else 0)
    else:
        options["start_new_session"] = True
    if text:
        options.update(text=True, encoding="utf-8", errors="replace")
    if contain and sys.platform == "win32":
        from nexus.adapters import process_job_win

        return process_job_win.spawn(
            argv, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if stderr is None else stderr, **options,
        )
    process = subprocess.Popen(
        argv, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL if stderr is None else stderr, **options,
    )
    if contain:
        process.nexus_job = process.pid  # type: ignore[attr-defined]  # the group it leads
        process.nexus_stop_lock = threading.Lock()  # type: ignore[attr-defined]
    return process


def kill_tree(process: subprocess.Popen, timeout: float = 10.0) -> bool:
    """Kill the process and its children; True once it is confirmed gone.

    The signal is sent even when the parent is already dead: children may survive it, hold the
    output pipe, and keep working. A contained process (`spawn(contain=True)`) is stopped through
    its job under Windows (every process of the job, orphans included), or through its process
    group under POSIX (killed, then waited for until empty; a descendant that left the group with
    `setsid` is neither killed nor seen: a known limit). Otherwise, on Windows `taskkill /T` needs
    a live parent to walk the tree: a child orphaned by an earlier death of its parent is missed.
    """
    job = getattr(process, "nexus_job", None)
    if job is not None:
        if sys.platform == "win32":
            from nexus.adapters import process_job_win

            return process_job_win.stop(process, job, timeout)
        return _stop_group(process, job, timeout)
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True, timeout=timeout, check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return True


def _contained_posix(process: subprocess.Popen) -> bool:
    return sys.platform != "win32" and getattr(process, "nexus_job", None) is not None


def exited(process: subprocess.Popen) -> bool:
    """Whether the process has ended. A contained POSIX leader is never reaped here: only
    `kill_tree` reaps it, once its group has been signalled (see `_stop_group`)."""
    if process.returncode is not None or not _contained_posix(process):
        return process.poll() is not None
    try:
        return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:  # reaped meanwhile by `kill_tree`
        return True


def wait_exited(process: subprocess.Popen) -> None:
    """Block until the process has ended; same rule as `exited` (no reaping of a contained POSIX
    leader)."""
    if process.returncode is not None or not _contained_posix(process):
        process.wait()
        return
    try:
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
    except ChildProcessError:
        pass


def _group_alive(pgid: int) -> bool:
    """Whether a process group of that id exists. A member this process may not signal still
    exists (`EPERM`): it counts as alive, so the stop stays unconfirmed (fail closed)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop_group(process: subprocess.Popen, pgid: int, timeout: float) -> bool:
    """POSIX: kill the group, reap its leader, then wait (bounded) until the group is empty.

    The group is signalled only while its leader is not reaped: a zombie leader keeps the id, so
    it still names our group. Once reaped, the id may be freed and taken by an unrelated group:
    the group is then only read, never signalled. Every exit detection of the adapters goes
    through `exited`/`wait_exited`, which never reap, so the leader is reaped here, after the
    signal; a leader reaped elsewhere with members left makes an unconfirmed stop (fail closed).
    Two stops of the same run (the reader's breach path and the tick) are serialized: otherwise
    one could reap the leader between the other's `returncode` check and its signal.
    """
    lock = getattr(process, "nexus_stop_lock", None)
    if lock is None:
        return _stop_group_locked(process, pgid, timeout)
    if not lock.acquire(timeout=timeout):
        return False
    try:
        return _stop_group_locked(process, pgid, timeout)
    finally:
        lock.release()


def _stop_group_locked(process: subprocess.Popen, pgid: int, timeout: float) -> bool:
    if getattr(process, "nexus_stopped", False):  # confirmed once: its id may be reused since
        return True
    deadline = time.monotonic() + timeout
    if process.returncode is None:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            return False
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
    while _group_alive(pgid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(GROUP_POLL)
    process.nexus_stopped = True  # type: ignore[attr-defined]
    return True
