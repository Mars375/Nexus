"""Decoding shared by the session readers (spec §6.5): one JSON line, one instant. Pure.

`decode` gives the JSON object of a line, `None` for a blank line, or a fixed bad code (`utf8`,
`json`, `not_object`). `instant` gives an aware UTC datetime that can be read back in Paris time,
or `None`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from nexus.clock import TZ

BOM = b"\xef\xbb\xbf"


def decode(data: bytes, at_file_start: bool) -> dict | str | None:
    if at_file_start and data.startswith(BOM):
        data = data[len(BOM):]
    try:
        raw = data.decode("utf-8")
    except UnicodeDecodeError:
        return "utf8"
    if not raw.strip():
        return None
    try:
        line = json.loads(raw)
    except (ValueError, RecursionError):  # a deep nesting fits in 1 MiB; so do 4 300 digits
        return "json"
    return line if isinstance(line, dict) else "not_object"


def instant(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
        if at.tzinfo is None:
            return None
        utc = at.astimezone(UTC)
        utc.astimezone(TZ)  # read back in Paris time: year 1 or 9999 would overflow there
    except (ValueError, OverflowError):
        return None
    return utc
