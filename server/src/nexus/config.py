"""Configuration de Nexus, lue depuis l'environnement."""

from __future__ import annotations

import ipaddress
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

from nexus.chats.settings import ChatSettings
from nexus.cron_hermes.settings import CronSettings
from nexus.hosts import normalize_host

TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
_LOOPBACK_ADDRESSES = (ipaddress.IPv4Address("127.0.0.1"), ipaddress.IPv6Address("::1"))
_HOSTS_MESSAGE = (
    "NEXUS_HOST : au plus une adresse de la boucle locale (127.0.0.1, localhost ou ::1) et une "
    "adresse IP du tailnet (100.64.0.0/10 ou fd7a:115c:a1e0::/48), séparées par une virgule, "
    "sans port, crochets ni zone (ADR-021)"
)


def _classify_host(entry: object) -> tuple[str, str]:
    """(`loopback` | `tailnet`, normal form) of one NEXUS_HOST entry; ValueError otherwise."""
    if not isinstance(entry, str) or not entry or not entry.isascii():
        raise ValueError
    if entry.lower() == "localhost":
        return "loopback", "localhost"
    address = ipaddress.ip_address(entry)
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None or address.ipv4_mapped is not None:
            raise ValueError
    if address in _LOOPBACK_ADDRESSES:
        return "loopback", str(address)
    if address in TAILNET_V4 or address in TAILNET_V6:
        return "tailnet", str(address)
    raise ValueError


def _normalize_hosts(hosts: object) -> tuple[str, ...]:
    """Validate NEXUS_HOST (ADR-021 D9, D10): at most one loopback and one tailnet address.

    The message never repeats a received value (ADR-006). The loopback entry comes first and
    `127.0.0.1` is added when there is none.
    """
    if not isinstance(hosts, tuple | list) or not hosts:
        raise ValueError(_HOSTS_MESSAGE)
    loopback: list[str] = []
    tailnet: list[str] = []
    for entry in hosts:
        try:
            kind, form = _classify_host(entry)
        except ValueError:
            raise ValueError(_HOSTS_MESSAGE) from None
        (loopback if kind == "loopback" else tailnet).append(form)
    if len(loopback) > 1 or len(tailnet) > 1:
        raise ValueError(_HOSTS_MESSAGE)
    return (loopback[0] if loopback else "127.0.0.1", *tailnet)


def _default_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Nexus"
    return Path.home() / ".nexus"


_HERMES_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# The Hermes session sources the conversation reader may read (plan PR 6, P6): a closed list.
# Only `cli` for now: the 70-character ids of the others are masked in a provenance reference,
# and only they hold duplicated rows. Opening another one takes a PR with a survey.
HERMES_SOURCES_ADMITTED: tuple[str, ...] = ("cli",)
# The default stays `cli` even once the admitted list grows: opening a source is a choice.
HERMES_SOURCES_DEFAULT: tuple[str, ...] = ("cli",)
_HERMES_SOURCES_MAX = 8
_HERMES_SOURCES_MESSAGE = (
    "NEXUS_CONV_HERMES_SOURCES : liste de sources Hermes séparées par des virgules ; "
    "seule cli est admise pour l'instant"
)
_ORIGIN = re.compile(r"[a-z][a-z0-9+.-]*://(\[[0-9a-f:.]+\]|[a-z0-9._-]+)(:[0-9]{1,5})?")


@dataclass(frozen=True)
class _Number:
    """One numeric setting: its variable, bounds and fixed message (#208, ADR-006).

    An integer lies in [low, high]; a decimal is finite and > low, and stays finite once
    multiplied by `scale` (minutes are turned into seconds). The message names the variable and
    what is expected, never the received value: a mispasted value can be a secret. An empty
    value is the default only where `empty_is_default` says so (the conversation sources);
    elsewhere it is refused, as before #208.
    """

    name: str
    kind: type[int] | type[float]
    low: int
    high: int | None
    message: str
    scale: int = 1
    empty_is_default: bool = False

    def admits(self, value: object) -> bool:
        # bool is an int in Python: refused for both kinds; an integer refuses float and str too.
        if self.kind is int:
            return type(value) is int and self.low <= value and (
                self.high is None or value <= self.high
            )
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return math.isfinite(value * self.scale) and value > self.low


def _integer(
    name: str, low: int, high: int | None, expected: str, *, empty_is_default: bool = False
) -> _Number:
    return _Number(
        name, int, low, high, f"{name} {expected}", empty_is_default=empty_is_default
    )


def _decimal(name: str, scale: int = 1) -> _Number:
    return _Number(name, float, 0, None, f"{name} doit être un nombre fini > 0", scale)


def _conv(name: str, low: int, high: int) -> _Number:
    return _integer(
        name, low, high, f": un entier de {low} à {high} est attendu", empty_is_default=True
    )


_NUMBERS = {
    "backup_keep": _integer("NEXUS_BACKUP_KEEP", 1, None, "doit être un entier ≥ 1"),
    "backup_interval_hours": _decimal("NEXUS_BACKUP_INTERVAL_HOURS"),
    "port": _integer("NEXUS_PORT", 1, 65535, "doit être un entier entre 1 et 65535"),
    "nodes_refresh_seconds": _decimal("NEXUS_NODES_REFRESH_SECONDS"),
    "run_max_minutes": _decimal("NEXUS_RUN_MAX_MINUTES", scale=60),
    # Conversation sources (spec §6.1).
    "conv_poll_seconds": _conv("NEXUS_CONV_POLL_SECONDS", 10, 3600),
    "conv_since_days": _conv("NEXUS_CONV_SINCE_DAYS", 1, 3650),
    "conv_retention_days": _conv("NEXUS_CONV_RETENTION_DAYS", 1, 3650),
}
# The conversation bounds as (variable, min, max, message), the shape their tests read.
_CONV_BOUNDS = {
    field: (number.name, number.low, number.high, number.message)
    for field, number in _NUMBERS.items()
    if field.startswith("conv_")
}
_CONV_WINDOW_MESSAGE = (
    "NEXUS_CONV_SINCE_DAYS : la fenêtre ne peut pas dépasser NEXUS_CONV_RETENTION_DAYS"
)
_ASCII_INT = re.compile(r"[0-9]{1,9}")
_ASCII_DECIMAL = re.compile(r"[0-9]{1,9}(\.[0-9]{1,9})?")


def _env_number(field: str, default: int | float) -> int | float:
    """A strict number from the environment: ASCII digits, plus one `.` for a decimal.

    Absent is the default; empty or blank is the default only for a setting whose
    `empty_is_default` is set, and refused otherwise. `int()`/`float()` alone would admit
    `1_000`, `+31`, `1e3`, `inf` or non-ASCII digits, and their error repeats the received
    text: the text is matched first and converted only once it matched, so no exception ever
    carries it. A refusal gives the same fixed message as the bound check.
    """
    number = _NUMBERS[field]
    received = os.environ.get(number.name)
    if received is None:
        return default
    raw = received.strip()
    if not raw:
        if number.empty_is_default:
            return default
        raise ValueError(number.message)
    pattern = _ASCII_INT if number.kind is int else _ASCII_DECIMAL
    if not pattern.fullmatch(raw):
        raise ValueError(number.message)
    return number.kind(raw)


def _env_root(name: str) -> Path | None:
    """A configured root, or None (the source is disabled): never a fallback on the home folder.

    The path itself is checked by `conversations.paths.check_root` when the source starts, so
    that no message ever repeats it.
    """
    raw = os.environ.get(name) or ""
    return Path(raw) if raw.strip() else None


def _env_hermes_sources() -> tuple[str, ...]:
    """`NEXUS_CONV_HERMES_SOURCES`: absent or blank is `cli`; otherwise a comma list of admitted
    sources, merged and sorted. Any other value is refused with a fixed message (ADR-006)."""
    raw = (os.environ.get("NEXUS_CONV_HERMES_SOURCES") or "").strip()
    if not raw:
        return HERMES_SOURCES_DEFAULT
    items = [item.strip() for item in raw.split(",")]
    if len(items) > _HERMES_SOURCES_MAX or any(i not in HERMES_SOURCES_ADMITTED for i in items):
        raise ValueError(_HERMES_SOURCES_MESSAGE)
    return tuple(sorted(set(items)))


def _hermes_sources_admitted(value: object) -> bool:
    return (isinstance(value, tuple) and 0 < len(value) <= _HERMES_SOURCES_MAX
            and all(isinstance(i, str) and i in HERMES_SOURCES_ADMITTED for i in value))


def _is_plain_origin(origin: str) -> bool:
    """Une origine sûre : schéma://hôte[:port] exactement (jamais `null`, chemin, identifiants)."""
    return _ORIGIN.fullmatch(origin) is not None


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    backup_keep: int = 14
    backup_interval_hours: float = 24.0
    # Loopback entry first, then at most one tailnet address (ADR-021 D9, D10).
    hosts: tuple[str, ...] = ("127.0.0.1",)
    port: int = 8765
    tailscale_bin: str = "tailscale"
    nodes_refresh_seconds: float = 60.0
    # Origines admises pour le CORS du REST et la poignée de main du WebSocket
    # (ex. l'origine de la WebView Tauri).
    allowed_origins: frozenset[str] = frozenset()
    # Noms d'hôte admis en plus de la boucle locale dans l'en-tête Host (ADR-020, D6).
    allowed_hosts: frozenset[str] = frozenset()
    # Codex adapter (ADR-023, D6, D7): the binary (None: look `codex` up on PATH), the git
    # repositories a run may work in (empty: no run can be handed to Codex), and the longest a
    # run may last before its process is killed and it is marked failed.
    codex_bin: str | None = None
    run_workdirs: tuple[Path, ...] = ()
    run_max_minutes: float = 60.0
    # Outside Windows the stop of a run's process tree is not confirmed (a descendant may leave
    # its process group): Codex, which has a shell, is registered there only when this is set
    # (`NEXUS_RUN_WEAK_CONTAINMENT=1`; tests and the e2e with a fake Codex), never for a real run.
    run_weak_containment: bool = False
    # Hermes adapter (ADR-023, lot G): opt-in, no fallback on PATH (the tests would reach the real
    # one); the Hermes profile that works for the agent `helios` (`default` on this machine).
    hermes_bin: str | None = None
    hermes_profile: str = "default"
    # Claude Code adapter (ADR-023, lot H): opt-in too, never looked up on PATH (the real `claude`
    # is installed on this machine and no test may reach it).
    claude_bin: str | None = None
    # Conversation sources (ADR-025 D1, D6): none is read unless its root is set, never `~`.
    conv_claude_root: Path | None = None
    conv_codex_root: Path | None = None
    conv_hermes_db: Path | None = None
    conv_hermes_sources: tuple[str, ...] = HERMES_SOURCES_DEFAULT
    conv_poll_seconds: int = 60
    conv_since_days: int = 31
    conv_retention_days: int = 31
    # Native chat channel (ADR-027): off by default, checked by its own `__post_init__`.
    chats: ChatSettings = ChatSettings()
    # Hermes cron jobs, read-only (ADR-028, PR A3a): off by default, checked by its own class.
    cron: CronSettings = CronSettings()

    def __post_init__(self) -> None:
        object.__setattr__(self, "hosts", _normalize_hosts(self.hosts))
        for name in self.allowed_hosts:
            if normalize_host(name) is None:
                raise ValueError(
                    "NEXUS_ALLOWED_HOSTS : chaque entrée doit être un nom d'hôte ou une "
                    "adresse IP seule, sans port, sans schéma, sans chemin ni joker"
                )
        if not _HERMES_PROFILE.fullmatch(self.hermes_profile):
            # Never the received value (ADR-006).
            raise ValueError("NEXUS_HERMES_PROFILE : minuscules, chiffres, - et _ (64 au plus)")

        for origin in self.allowed_origins:
            if not _is_plain_origin(origin):
                # Jamais la valeur reçue dans le message (ADR-006).
                raise ValueError(
                    "NEXUS_ALLOWED_ORIGINS : chaque origine doit avoir la forme "
                    "schéma://hôte[:port], sans chemin, sans identifiants et sans requête"
                )

        for field, number in _NUMBERS.items():
            if not number.admits(getattr(self, field)):
                # Never the received value (ADR-006, #208).
                raise ValueError(number.message)
        if self.conv_since_days > self.conv_retention_days:
            raise ValueError(_CONV_WINDOW_MESSAGE)
        if not _hermes_sources_admitted(self.conv_hermes_sources):
            raise ValueError(_HERMES_SOURCES_MESSAGE)  # never the received value

    @property
    def loopback_host(self) -> str:
        return self.hosts[0]

    @property
    def tailnet_host(self) -> str | None:
        return self.hosts[1] if len(self.hosts) > 1 else None

    @property
    def host_literals(self) -> frozenset[str]:
        """The IP addresses of NEXUS_HOST (not `localhost`): admitted as `Host` (ADR-021 D11)."""
        return frozenset(h for h in self.hosts if h != "localhost")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nexus.db"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.db_path.as_posix()}"

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            data_dir=Path(os.environ.get("NEXUS_DATA_DIR") or _default_data_dir()),
            backup_keep=_env_number("backup_keep", 14),
            backup_interval_hours=_env_number("backup_interval_hours", 24.0),
            hosts=tuple(
                item.strip() for item in os.environ.get("NEXUS_HOST", "127.0.0.1").split(",")
            ),
            port=_env_number("port", 8765),
            tailscale_bin=os.environ.get("NEXUS_TAILSCALE_BIN", "tailscale"),
            nodes_refresh_seconds=_env_number("nodes_refresh_seconds", 60.0),
            allowed_origins=frozenset(
                item.strip()
                for item in os.environ.get("NEXUS_ALLOWED_ORIGINS", "").split(",")
                if item.strip()
            ),
            allowed_hosts=frozenset(
                item.strip().lower()
                for item in os.environ.get("NEXUS_ALLOWED_HOSTS", "").split(",")
                if item.strip()
            ),
            codex_bin=os.environ.get("NEXUS_CODEX_BIN") or None,
            run_workdirs=tuple(
                Path(item.strip())
                for item in os.environ.get("NEXUS_RUN_WORKDIRS", "").split(os.pathsep)
                if item.strip()
            ),
            run_max_minutes=_env_number("run_max_minutes", 60.0),
            run_weak_containment=os.environ.get("NEXUS_RUN_WEAK_CONTAINMENT") == "1",
            hermes_bin=os.environ.get("NEXUS_HERMES_BIN") or None,
            hermes_profile=os.environ.get("NEXUS_HERMES_PROFILE") or "default",
            claude_bin=os.environ.get("NEXUS_CLAUDE_BIN") or None,
            conv_claude_root=_env_root("NEXUS_CONV_CLAUDE_ROOT"),
            conv_codex_root=_env_root("NEXUS_CONV_CODEX_ROOT"),
            conv_hermes_db=_env_root("NEXUS_CONV_HERMES_DB"),
            conv_hermes_sources=_env_hermes_sources(),
            conv_poll_seconds=_env_number("conv_poll_seconds", 60),
            conv_since_days=_env_number("conv_since_days", 31),
            conv_retention_days=_env_number("conv_retention_days", 31),
            chats=ChatSettings.from_env(),
            cron=CronSettings.from_env(),
        )
