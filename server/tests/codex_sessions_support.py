"""Invented Codex rollouts for the ingestion tests (ADR-025): `.jsonl.zst` built at runtime.

Everything lives under `tmp_path`: no test ever reads Loïc's real `~/.codex`, and no `codex` is
ever run. The line shapes follow the survey of the spec §3.2 (structure only); every value is
invented. Secrets are built at runtime.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import zstandard
from claude_sessions_support import NOW, stamp, touch

DAY = ("2026", "11", "27")


def new_session() -> str:
    return str(uuid.uuid4())


def session_meta(session: str, *, cwd: str = "F:\\Projet\\Ex", at: datetime = NOW,
                 **extra) -> dict:
    payload = {"id": session, "cwd": cwd, "timestamp": stamp(at), **extra}
    return {"type": "session_meta", "ordinal": 0, "timestamp": stamp(at), "payload": payload}


def message(ordinal: int, role: str, texts: list[str] | None = None, *, at: datetime = NOW,
            blocks: list | None = None) -> dict:
    kind = "output_text" if role == "assistant" else "input_text"
    content = blocks if blocks is not None else [{"type": kind, "text": t} for t in texts or []]
    return {"type": "response_item", "ordinal": ordinal, "timestamp": stamp(at),
            "payload": {"type": "message", "role": role, "content": content}}


def item(ordinal: int, payload_type: str, *, at: datetime = NOW, **payload) -> dict:
    return {"type": "response_item", "ordinal": ordinal, "timestamp": stamp(at),
            "payload": {"type": payload_type, **payload}}


def other(ordinal: int, kind: str, *, at: datetime = NOW, **payload) -> dict:
    return {"type": kind, "ordinal": ordinal, "timestamp": stamp(at), "payload": payload}


def exchange(n: int, *, start: datetime = NOW - timedelta(hours=1), first: int = 1,
             body: str = "message") -> list[dict]:
    """`n` alternating user and assistant messages, one second apart, ordinals from `first`."""
    return [message(first + i, "user" if i % 2 == 0 else "assistant", [f"{body} {i}"],
                    at=start + timedelta(seconds=i)) for i in range(n)]


def encode(line: dict | bytes) -> bytes:
    if isinstance(line, bytes):
        return line
    return json.dumps(line, ensure_ascii=False).encode("utf-8") + b"\n"


def compress(data: bytes, *, frames: int = 1, level: int = 3) -> bytes:
    """`data` in `frames` zstd frames of about the same size."""
    if frames <= 1:
        return zstandard.ZstdCompressor(level=level).compress(data)
    size = -(-len(data) // frames)
    return b"".join(zstandard.ZstdCompressor(level=level).compress(data[i:i + size])
                    for i in range(0, len(data), size))


def rollout_path(root: Path, session: str, *, day: tuple[str, str, str] = DAY) -> Path:
    return root.joinpath(*day) / f"rollout-2026-11-27T10-00-00-{session}.jsonl.zst"


def write_rollout(root: Path, lines: list, *, session: str | None = None,
                  name_session: str | None = None, mtime: datetime | None = NOW - timedelta(
                      hours=1), frames: int = 1, raw: bytes | None = None) -> Path:
    """A rollout under `root/AAAA/MM/JJ`; `lines` are dicts or raw bytes (with their `\\n`).
    The file name carries `name_session` (default: `session`)."""
    session = session or new_session()
    path = rollout_path(root, name_session or session)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = raw if raw is not None else compress(b"".join(encode(x) for x in lines),
                                                frames=frames)
    path.write_bytes(data)
    if mtime is not None:
        touch(path, mtime)
    return path
