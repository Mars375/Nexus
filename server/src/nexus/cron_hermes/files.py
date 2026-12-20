"""A bounded, confined read of one file of the cron folder (plan A3a C2, C9).

The path is always `resolved folder / constant name`, never a name read from the disk, and the
folder is never listed. `lstat` first (a regular file, no link nor reparse point, one hard link,
within the cap), then a read-only descriptor whose `fstat` gives the same identity, read in one
go up to the cap plus one byte, and **closed before any decoding**: on Windows an open
descriptor makes Hermes' atomic replace fail and fall back to an in-place rewrite.
Errors are fixed kinds; no `OSError` (which carries the file name) is chained to them.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

from nexus.adapters.run_commit_scan import is_link
from nexus.conversations.paths import OPEN_FLAGS

MISSING, REFUSED, TOO_LARGE, UNREADABLE = "missing", "refused", "too_large", "unreadable"


class CronFileError(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _no_hook(_path: Path) -> None:
    return None


# Called between the `lstat` and the `open` (the tests swap the file there).
after_lstat: Callable[[Path], None] = _no_hook


def _ident(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _lstat(path: Path) -> os.stat_result:
    kind = None
    try:
        return os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        kind = MISSING
    except OSError:
        kind = UNREADABLE
    raise CronFileError(kind)


def _open(path: Path) -> int:
    kind = None
    try:
        # Non-blocking: a FIFO swapped in after the `lstat` must not hang the open (POSIX); the
        # `fstat` below refuses it. No effect on a regular file. `OPEN_FLAGS` is shared: kept.
        return os.open(path, OPEN_FLAGS | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        kind = MISSING
    except OSError:
        kind = UNREADABLE
    raise CronFileError(kind)


def _read_all(fd: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while size <= limit:
        chunk = os.read(fd, limit + 1 - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def read_capped(folder: Path, name: str, limit: int) -> bytes:
    """The bytes of `folder/name`, at most `limit`, or `CronFileError`."""
    path = folder / name
    info = _lstat(path)
    if is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise CronFileError(REFUSED)
    if info.st_size > limit:
        raise CronFileError(TOO_LARGE)
    after_lstat(path)
    fd = _open(path)
    kind = None
    try:
        opened = os.fstat(fd)
        if _ident(opened) != _ident(info) or not stat.S_ISREG(opened.st_mode):
            kind = REFUSED
        else:
            data = _read_all(fd, limit)
    except OSError:
        kind = UNREADABLE
    finally:
        os.close(fd)
    if kind is not None:
        raise CronFileError(kind)
    if len(data) > limit:
        raise CronFileError(TOO_LARGE)
    return data
