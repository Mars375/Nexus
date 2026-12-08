"""The outgoing text of the native chat (ADR-027, spec lot 2 §3.4; plan PR 2, N4, N5, N7). Pure.

The text is never trimmed nor rewritten: what is stored is what is sent, the masking aside.
It is checked raw (empty, control characters, length in code points, the unit of SQLite's
`length()`), masked by `nexus.secrets.redact`, then checked again (the masking may lengthen a
text, or leave nothing but marks). The SHA-256 fingerprint of the masked text is what Loïc
confirms; it never enters `redact` (which would mask it), a log line nor the database.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from nexus import secrets

TEXT_MAX = 8000
# C0 controls but tab, line feed and carriage return, and DEL: NUL breaks the body CHECK, and
# \x02/\x03 are the highlight marks of `snippet()`. Removing them would change the text silently.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class TextRefused(ValueError):
    """A 422 with a fixed message that never repeats the text nor the key."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Composed:
    """The text as it will be stored and sent, whether the masking changed it, and its print."""

    masked: str
    changed: bool
    sha256: str


def _empty() -> TextRefused:
    return TextRefused("text_empty", "texte : un message vide ne part pas")


def _too_long() -> TextRefused:
    return TextRefused("text_too_long", f"texte : {TEXT_MAX} caractères au plus, masquage compris")


def check_raw(text: str) -> None:
    """The received text: not blank, no control character, at most `TEXT_MAX` code points.
    The length is checked before any masking: `redact` never runs on a text too long."""
    if text.strip() == "":
        raise _empty()
    if _CONTROL.search(text):
        raise TextRefused("text_invalid", "texte : caractère de contrôle interdit")
    if len(text) > TEXT_MAX:
        raise _too_long()


def fingerprint(masked: str) -> str:
    return hashlib.sha256(masked.encode("utf-8")).hexdigest()


def mask(text: str) -> Composed:
    """`text` (already through `check_raw`) masked, then checked again."""
    masked = secrets.redact(text)[0]
    if len(masked) > TEXT_MAX:
        raise _too_long()
    changed = masked != text
    # Nothing but marks and blanks left: a turn of Helios for nothing.
    if changed and masked.replace(secrets.REDACTED, "").strip() == "":
        raise _empty()
    return Composed(masked=masked, changed=changed, sha256=fingerprint(masked))


def check_client_key(key: str) -> None:
    """A key the masking would change is refused, never masked: masked, two keys would become
    equal (checklist §1). A UUID with dashes always passes."""
    if secrets.redact(key)[1]:
        raise TextRefused(
            "secret_in_client_key",
            "client_key : ne doit contenir aucun secret ; un UUID avec tirets convient",
        )


def confirmation_needed(composed: Composed, confirm: str | None) -> bool:
    """True when the request must be answered with the masked text to confirm (N7): the masking
    changed the text and the print is missing or stale, or any print given is stale."""
    if confirm is None:
        return composed.changed
    return confirm != composed.sha256
