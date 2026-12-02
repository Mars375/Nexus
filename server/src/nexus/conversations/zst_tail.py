"""Reading of a Codex `.jsonl.zst` rollout on a descriptor the caller already opened (spec §6.3).

Pure: no path, no database. The compressed source is bounded by the size `lstat` saw before the
open (plan A5), the zstd window by `WINDOW_MAX` (a frame that declares more is refused), and the
decompressed stream by `CAP` (past it the file is `too_large`; what was read is kept). A stream
has no random access: a resume at `start` decompresses and drops the bytes before it, keeping
only line 0 (`head_line`, for the `session_meta` check); those bytes count against `CAP` but not
against the budget. A stream that ends silently (cut mid-frame) is a normal end: `zstandard`
does not tell it from a clean one. Invalid bytes set `error`; the complete lines returned before
it are kept, though the bytes of the failing read are lost. Nothing here logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

import zstandard

from nexus.conversations import jsonl_tail
from nexus.conversations.jsonl_tail import Tail, scan_lines

CAP = 256 << 20  # decompressed bytes
WINDOW_MAX = 1 << 23  # 8 MiB: levels 1 to 19 fit; the real rollouts declare 2 MiB at most
CHUNK = 1 << 16
SEEK_CHUNK = 1 << 20


@dataclass(frozen=True)
class ZstTail:
    tail: Tail
    head_line: bytes | None  # line 0 when the read resumed past it (None: not complete)
    too_large: bool  # the stream goes past `CAP`
    error: bool  # zstd refused the stream (invalid bytes, window too large)


class _Bounded:
    """The raw source of the decompressor: never more than `end` bytes of the descriptor."""

    def __init__(self, fd: int, end: int) -> None:
        self.fd, self.left = fd, end

    def read(self, size: int = -1) -> bytes:
        if self.left <= 0:
            return b""
        size = self.left if size is None or size < 0 else min(size, self.left)
        data = os.read(self.fd, size)
        self.left -= len(data)
        return data


class _Stream:
    """`read(n)` on the decompressed stream; a zstd error ends it and is remembered."""

    def __init__(self, reader) -> None:
        self.reader, self.error, self.total = reader, False, 0

    def read(self, size: int) -> bytes:
        if self.error or size <= 0:
            return b""
        try:
            data = self.reader.read(size)
        except zstandard.ZstdError:  # never logged: its text may name the input
            self.error = True
            return b""
        self.total += len(data)
        return data


def _skip_to(stream: _Stream, start: int) -> tuple[bytes | None, bool]:
    """Drop the bytes before `start`; returns line 0 if complete, and whether `start` was met."""
    line_max = jsonl_tail.LINE_MAX
    head, state, pos = bytearray(), "open", 0  # state: open | done | too_long
    while pos < start:
        data = stream.read(min(SEEK_CHUNK, start - pos))
        if not data:
            return (bytes(head) if state == "done" else None), False
        pos += len(data)
        if state == "open":
            cut = data.find(b"\n")
            head += data if cut < 0 else data[:cut]
            if len(head) > line_max:  # never a valid head: not kept
                state, head = "too_long", bytearray()
            elif cut >= 0:
                state = "done"
    return (bytes(head) if state == "done" else None), True


def read_zst(fd: int, *, compressed_end: int, start: int, budget: int,
             skipping: bool) -> ZstTail:
    os.lseek(fd, 0, os.SEEK_SET)
    decompressor = zstandard.ZstdDecompressor(max_window_size=WINDOW_MAX)
    # `closefd=False`: the descriptor stays the caller's, closed by `paths.opened`.
    with decompressor.stream_reader(_Bounded(fd, compressed_end), read_size=CHUNK,
                                    read_across_frames=True, closefd=False) as reader:
        return _read(_Stream(reader), start=start, budget=budget, skipping=skipping)


def _read(stream: _Stream, *, start: int, budget: int, skipping: bool) -> ZstTail:
    cap = CAP  # read at call time: tests lower it
    head_line = None
    if start > 0:
        head_line, met = _skip_to(stream, start)
        if not met:  # the stream ends (or fails) before the cursor: nothing more to read
            empty = Tail([], start, False, 0, 0, not stream.error)
            return ZstTail(empty, head_line, False, stream.error)
    tail = scan_lines(stream.read, start=start, end=cap, budget=budget, skipping=skipping)
    too_large = False
    if not stream.error and tail.at_end and stream.total >= cap:
        # `scan_lines` stops at `end`: one more byte tells a stream of exactly `cap` bytes
        # from a longer one.
        too_large = bool(stream.read(1))
    if stream.error or too_large:
        tail = replace(tail, at_end=False)
    return ZstTail(tail, head_line, too_large, stream.error)
