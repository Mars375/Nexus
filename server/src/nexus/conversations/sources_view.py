"""What `GET /api/conversation-sources` shows of each reader (ADR-025, PR 4; O2).

States: `disabled` (no setting, or Hermes set before its reader ships: `reader_not_shipped`),
`pending` (set, no pass since the start), then those of the code as they are (`ok`, `partial`,
`degraded`, `unavailable`, `interrupted`). Codes are fixed words from an allow list; anything
else is folded under `other`, so a future code (or a bug) never carries a value out. Messages
come from a fixed French table. No path, root or session id is ever part of the view.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from nexus.config import Settings
from nexus.conversations import ingest, ingest_codex, paths
from nexus.conversations.models import SOURCES
from nexus.conversations.state import SourceStatus

OTHER = "other"
# Codes a listing counts (`paths._walk`), on top of the readers' own.
LISTING_CODES = frozenset({
    "level_dir_unreadable", "level_dir_is_link", "level_dir_outside", "file_unreadable",
    "file_is_link", "not_a_file", "file_hard_linked", "file_outside",
})
STATUS_CODES = frozenset(paths.MESSAGES) | {"db_busy", "db_error", "stopping",
                                             "reader_not_shipped"}
KNOWN_CODES = (LISTING_CODES | ingest.CODES | ingest_codex.CODES | STATUS_CODES
               | {"recent", OTHER})
MESSAGES = {
    **{code: text for code, text in paths.MESSAGES.items() if code.startswith("root_")},
    "substituted": paths.MESSAGES["substituted"],
    "db_busy": "passe interrompue : index occupé, reprise au tour suivant",
    "db_error": "passe interrompue : erreur de l'index des conversations",
    "stopping": "passe interrompue par l'arrêt du serveur",
    "reader_not_shipped": "lecteur Hermes pas encore livré : réglage ignoré",
    OTHER: "code inconnu",
}
_STATES = frozenset({"ok", "partial", "degraded", "unavailable", "interrupted"})
# Sources with a shipped reader, and the setting that turns each on.
_READERS = {ingest.SOURCE: "conv_claude_root", ingest_codex.SOURCE: "conv_codex_root"}


def visible(settings: Settings) -> frozenset[str]:
    """The sources whose rows the API shows: a reader shipped and its setting present (O3)."""
    return frozenset(s for s, field in _READERS.items() if getattr(settings, field) is not None)


def _known(code: str | None) -> str | None:
    return None if code is None else code if code in KNOWN_CODES else OTHER


def _codes(counts: Counter) -> dict[str, int]:
    folded: Counter = Counter()
    for code, n in counts.items():
        if n:
            folded[_known(code)] += n
    return dict(sorted(folded.items()))


def view(settings: Settings, status: dict[str, SourceStatus],
         counts: dict[str, tuple[int, int]], now: datetime) -> list[dict]:
    shown = visible(settings)
    out = []
    for source in SOURCES:
        current = status.get(source) if source in shown else None
        code: str | None = None
        if source not in shown:
            state = "disabled"
            if source == "hermes" and settings.conv_hermes_db is not None:
                code = "reader_not_shipped"
        elif current is None:
            state = "pending"
        else:
            state = current.state if current.state in _STATES else "unavailable"
            code = _known(current.code)
        last = current.last_pass_at if current else None
        conversations, messages = counts.get(source, (0, 0)) if source in shown else (0, 0)
        out.append({
            "source": source, "enabled": source in shown, "state": state, "code": code,
            "message": MESSAGES.get(code) if code else None, "last_pass_at": last,
            "files_read": current.files_read if current else 0,
            "messages_written": current.messages_written if current else 0,
            "bytes_read": current.bytes_read if current else 0,
            "lines_judged": current.lines_judged if current else 0,
            "codes": _codes(current.codes) if current else {},
            "conversations": conversations, "messages": messages,
            "measured_at": last or now,
        })
    return out
