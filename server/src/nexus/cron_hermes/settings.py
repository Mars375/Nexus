"""`NEXUS_CRON_HERMES_DIR` and the check of the folder it names (plan A3a C1, C2; spec I4, I8).

Standalone, like `chats/settings.py`: `nexus.config` imports this module. Absent or blank: off,
nothing is touched. Otherwise a local absolute path whose last name is exactly `cron`; the text
checks run on the raw value (same result on every system) and refuse with a fixed message that
names the variable, never the value (ADR-006). The checks that touch the disk (`check_dir`) run
when the reader is built and again before each read: the configured path is `lstat`-ed before it
is resolved, so a link or a junction on the folder itself is seen (`conversations.paths`).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from nexus.adapters.run_commit_scan import is_link

VARIABLE = "NEXUS_CRON_HERMES_DIR"
NAME = "cron"
MESSAGE = f"{VARIABLE} : chemin absolu d'un dossier local nommé exactement {NAME} attendu"
REFUSED = f"{VARIABLE} refusé : lien, point de jonction, chemin réseau ou pas un dossier"


class CronDirMissing(Exception):
    """The folder does not exist (yet): the section is `unavailable`, the start goes on."""


class CronDirRefused(Exception):
    """The folder exists but is not admitted: refused at start, `unavailable` at a read."""


def _is_network(text: str) -> bool:
    """`\\\\server\\share`, `\\\\?\\…`, `\\\\.\\…`, `//server` and their mixes."""
    return len(text) >= 2 and text[0] in "\\/" and text[1] in "\\/"


def _admitted(path: object) -> bool:
    if not isinstance(path, Path):
        return False
    text = str(path)
    return path.is_absolute() and path.name == NAME and not _is_network(text)


@dataclass(frozen=True)
class CronSettings:
    # Off by default (I4): no fallback on `%LOCALAPPDATA%` nor `~/.hermes`.
    hermes_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.hermes_dir is not None and not _admitted(self.hermes_dir):
            raise ValueError(MESSAGE)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> CronSettings:
        raw = environ.get(VARIABLE) or ""
        if not raw.strip():
            return cls()
        # The raw text first: `Path` would fold `//server` or drop a trailing separator.
        if _is_network(raw):
            raise ValueError(MESSAGE)
        return cls(hermes_dir=Path(raw))


def _ident(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def check_dir(configured: Path) -> Path:
    """The resolved folder, or `CronDirMissing` / `CronDirRefused` (never carrying the path)."""
    return checked_dir(configured)[0]


def checked_dir(configured: Path) -> tuple[Path, tuple[int, int]]:
    """The resolved folder and its `(st_dev, st_ino)`, or `CronDirMissing` / `CronDirRefused`.

    The reader checks again after its reads and compares the identity: a folder swapped for a
    link or another folder while the files were read gives `cron_dir_refused`.

    The exception is raised after the `except` block, so that no `OSError` (which carries the
    file name) is chained to it.
    """
    missing = False
    try:
        info = os.lstat(configured)
    except (FileNotFoundError, NotADirectoryError):
        missing = True
    except OSError:
        info = None
    if missing:
        raise CronDirMissing
    if info is None or is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise CronDirRefused
    resolved: Path | None = None
    try:
        resolved = configured.resolve(strict=True)
        final = os.lstat(resolved)
    except OSError:
        resolved = None
    if resolved is None:
        raise CronDirRefused
    # A folder swapped between the two `lstat` resolves elsewhere; a junction *above* the folder
    # keeps its identity and is admitted (ADR-025 R1). A network drive resolves to a UNC path.
    if (resolved.name != NAME or _is_network(str(resolved))
            or _ident(final) != _ident(info) or is_link(final)):
        raise CronDirRefused
    return resolved, _ident(info)
