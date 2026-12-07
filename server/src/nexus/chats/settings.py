"""Settings of the native chat channel (ADR-027, M12, M13), read from the environment.

Standalone: `nexus.config` imports this module, so it cannot import `nexus.config` back. Every
refusal gives a fixed message that names the variable and never the received value (ADR-006):
a mispasted value can be a secret. The text is matched before any conversion, so no exception
ever carries it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nexus.config import Settings

GATEWAY_VARIABLE = "NEXUS_CHAT_HERMES_GATEWAY"
REPLY_MAX_VARIABLE = "NEXUS_CHAT_REPLY_MAX_MINUTES"
GATEWAY_MESSAGE = "NEXUS_CHAT_HERMES_GATEWAY : 0 ou 1 attendu"
REPLY_MAX_MESSAGE = "NEXUS_CHAT_REPLY_MAX_MINUTES : un entier de 1 à 240 est attendu"
REPLY_MAX_DEFAULT = 30
REPLY_MAX_LOW = 1
REPLY_MAX_HIGH = 240
_ASCII_INT = re.compile(r"[0-9]{1,9}")


@dataclass(frozen=True)
class ChatSettings:
    # Off by default: a typo on this switch, which makes Nexus talk to Hermes, refuses the start
    # instead of turning the channel off in silence (M12).
    hermes_gateway: bool = False
    # The longest an answer is awaited before the message becomes `unknown` (used by PR 3).
    reply_max_minutes: int = REPLY_MAX_DEFAULT

    def __post_init__(self) -> None:
        # Exact types: a bool is not an integer here, and 1 is not a boolean.
        if type(self.hermes_gateway) is not bool:
            raise ValueError(GATEWAY_MESSAGE)
        if type(self.reply_max_minutes) is not int or not (
            REPLY_MAX_LOW <= self.reply_max_minutes <= REPLY_MAX_HIGH
        ):
            raise ValueError(REPLY_MAX_MESSAGE)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> ChatSettings:
        return cls(
            hermes_gateway=_gateway(environ.get(GATEWAY_VARIABLE)),
            reply_max_minutes=_reply_max(environ.get(REPLY_MAX_VARIABLE)),
        )


def _gateway(received: str | None) -> bool:
    """Absent, empty, blank or `0`: off; `1`: on; anything else is refused."""
    raw = (received or "").strip()
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError(GATEWAY_MESSAGE)


def _reply_max(received: str | None) -> int:
    """Absent, empty or blank: the default; 1 to 9 ASCII digits within bounds; else refused."""
    raw = (received or "").strip()
    if not raw:
        return REPLY_MAX_DEFAULT
    if not _ASCII_INT.fullmatch(raw):
        raise ValueError(REPLY_MAX_MESSAGE)
    value = int(raw)
    if not REPLY_MAX_LOW <= value <= REPLY_MAX_HIGH:
        raise ValueError(REPLY_MAX_MESSAGE)
    return value


def gateway_enabled(settings: Settings) -> bool:
    """The channel is on only with the switch and a Hermes binary (M13): the switch alone leaves
    it off without refusing the start, so tasks and runs never fall for an unusable chat."""
    return settings.chats.hermes_gateway and settings.hermes_bin is not None
