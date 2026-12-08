"""`hermes gateway attach --json` for the native chat (plan lot 2 PR 3, G2 to G6).

Never `--start`, `--recover` nor any other sub-command: Nexus starts nothing of Loïc's. The call
is bounded like `hermes_cli.call` (a list of arguments, never a shell, its own process group, a
timeout that kills the tree, stdout capped) but has its own runner: `hermes_cli.call` always
prefixes `kanban --board nexus`, and its `Result` keeps stdout, where the ticket is.

The ticket is never kept: only its presence is checked. `Attach` keeps what a connection needs,
none of it in its `repr`. Every refusal is `GatewayError(code)` with a fixed code, raised outside
any `except` block: an exception raised while handling another keeps it in `__context__` (even
with `from None`), and a `JSONDecodeError` carries the whole output, ticket included. stderr is
discarded unread; Hermes's `message` and `detail` are never read.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from nexus.adapters import codex_process, hermes_cli

ATTACH_SECONDS = 20.0
DRAIN_SECONDS = 5.0  # after the exit: a descendant may still hold stdout
STDOUT_MAX = 64 * 1024
PROTOCOL = "hermes-gateway-v1"
PROTOCOLS_MAX = 4
URL_PATH = "/api/ws"
LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
# A subprotocol is an RFC 6455 token (a `Sec-WebSocket-Protocol` value).
TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,1024}")
PRINTABLE = re.compile(r"[!-~]{1,2048}")  # visible ASCII, no space: urlsplit drops some blanks
EXIT_CODES = {3: "gateway_incompatible", 4: "gateway_profile", 5: "gateway_timeout",
              6: "gateway_draining", 7: "gateway_inaccessible"}
# The codes of a failure before any frame (G10); the WebSocket ones arrive with PR 3b.
BEFORE_FRAME = frozenset({
    "hermes_bin_missing", "gateway_down", "gateway_timeout", "gateway_incompatible",
    "gateway_profile", "gateway_draining", "gateway_inaccessible", "gateway_not_local",
    "gateway_outdated", "gateway_protocol", "gateway_session_id", "gateway_transcript",
})


class GatewayError(Exception):
    """A refusal of the gateway: its message is its code, from a closed list, nothing else."""

    def __init__(self, code: str) -> None:
        if code not in BEFORE_FRAME:
            raise ValueError("code de passerelle inconnu")
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Attach:
    """What one connection needs: kept in memory for it, then dropped. `protocols` carries the
    ticket; `profile_id` may be a path: none is ever stored, logged or served."""

    url: str = field(repr=False)
    protocols: tuple[str, ...] = field(repr=False)
    profile_id: str = field(repr=False)


def attach(settings, environ=None) -> Attach:
    """One `attach`, bounded; `GatewayError` with a fixed code when it is not usable."""
    found = _attach(settings, environ)
    if isinstance(found, str):
        raise GatewayError(found)
    return found


def _attach(settings, environ) -> Attach | str:
    binary = shutil.which(settings.hermes_bin) if settings.hermes_bin else None
    if binary is None:
        return "hermes_bin_missing"
    if settings.hermes_profile != "default":  # only the default profile (G5): no process
        return "gateway_profile"
    env = codex_process.child_env(environ, hermes_cli.ENV_ALLOW)
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    try:
        process = codex_process.spawn(
            [binary, "gateway", "attach", "--json"], str(settings.data_dir), env, text=False,
            stderr=None, stdin=subprocess.DEVNULL, hide_window=True)
    except OSError:
        return "gateway_down"
    output = _run(process)
    if output is None:
        return "gateway_down"
    if process.returncode != 0:
        return EXIT_CODES.get(process.returncode, "gateway_down")
    return _read(output)


def _run(process: subprocess.Popen) -> bytes | None:
    """stdout, at most `STDOUT_MAX + 1` bytes kept (the rest drained and dropped); None on a
    timeout (the tree is killed) or when stdout stays open after the exit."""
    kept = bytearray()

    def drain() -> None:
        try:
            while block := process.stdout.read1(65536):
                if len(kept) <= STDOUT_MAX:
                    kept.extend(block[: STDOUT_MAX + 1 - len(kept)])
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=drain, name="nexus-chat-attach", daemon=True)
    reader.start()
    try:
        process.wait(timeout=ATTACH_SECONDS)
    except subprocess.TimeoutExpired:
        timed_out = True
    else:
        timed_out = False
    if timed_out:
        codex_process.kill_tree(process)
        reader.join(DRAIN_SECONDS)
        return None
    reader.join(DRAIN_SECONDS)
    if reader.is_alive():
        codex_process.kill_tree(process)
        return None
    return bytes(kept)


def _refuse_constant(_name: str) -> None:
    raise ValueError("constante refusée")


def _read(output: bytes) -> Attach | str:
    """G3, in order: one JSON object, ready with a ticket, protocol, local URL, code, profile."""
    if len(output) > STDOUT_MAX:
        return "gateway_incompatible"
    try:
        payload = json.loads(output.decode("utf-8"), parse_constant=_refuse_constant)
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        payload = None
    if not isinstance(payload, dict):
        return "gateway_incompatible"
    ticket = payload.get("ticket")
    if payload.get("state") != "ready" or not isinstance(ticket, str) or not ticket:
        return "gateway_inaccessible"
    protocols = payload.get("protocols")
    if payload.get("protocol") != PROTOCOL or not _protocols_ok(protocols):
        return "gateway_incompatible"
    url = payload.get("url")
    if not _local(url):
        return "gateway_not_local"
    endpoint = payload.get("endpoint")
    if not isinstance(endpoint, dict):
        return "gateway_incompatible"
    ours, theirs = payload.get("client_code_sha"), endpoint.get("code_sha")
    if not (_text(ours) and _text(theirs)):
        return "gateway_incompatible"
    if ours != theirs:
        return "gateway_outdated"
    profile_id = endpoint.get("profile_id")
    if not default_profile(profile_id):
        return "gateway_profile"
    return Attach(url=url, protocols=tuple(protocols), profile_id=profile_id)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _protocols_ok(protocols: object) -> bool:
    return (isinstance(protocols, list) and 1 <= len(protocols) <= PROTOCOLS_MAX
            and all(isinstance(p, str) and TOKEN.fullmatch(p) for p in protocols)
            and PROTOCOL in protocols)


def _local(url: object) -> bool:
    """G4: `ws`, a loopback host, an explicit port, exactly `/api/ws`, nothing else. The text is
    compared with the URL rebuilt from its parts: `urlsplit` drops blanks, an empty `?` or `#`."""
    if not isinstance(url, str) or not PRINTABLE.fullmatch(url):
        return False
    try:
        parts = urlsplit(url)
        port, host = parts.port, parts.hostname
    except ValueError:  # a bracket left open, a port out of range
        return False
    if (parts.scheme != "ws" or host not in LOCAL_HOSTS or port is None
            or not 1 <= port <= 65535):
        return False
    shown = f"[{host}]" if ":" in host else host
    return url == f"ws://{shown}:{port}{URL_PATH}"


def default_profile(profile_id: object) -> bool:
    """G5: the profile served is `default`. A bare name must be `default`; a path is a profile
    home when its parent directory is `profiles` (how Hermes reads `<root>/profiles/<name>`),
    otherwise it is the root, so `default`."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        return False
    if "/" not in profile_id and "\\" not in profile_id:
        return profile_id == "default"
    parts = [part for part in re.split(r"[\\/]", profile_id) if part]
    return not (len(parts) >= 2 and parts[-2].lower() == "profiles")
