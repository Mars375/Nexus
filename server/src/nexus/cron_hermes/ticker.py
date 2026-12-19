"""The scheduler's heartbeat files (plan A3a C10): two instants, nothing else.

`ticker_heartbeat` is `<epoch> <pid>` and `ticker_last_success` is `<epoch>` (ASCII, one line,
established by Hermes' `record_ticker_heartbeat` and checked by pattern at the survey). The pid
is matched, never kept nor answered. A missing, linked, oversized or unexpected file is null.
No verdict (« alive », « OK ») is drawn here: the age is the view's business.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from nexus.clock import TZ
from nexus.cron_hermes.files import CronFileError, read_capped

SIZE_MAX = 64
EPOCH_MAX = 32503680000  # 3000-01-01T00:00:00Z
_EPOCH = rb"([0-9]{1,11}(?:\.[0-9]{1,9})?)"
_HEARTBEAT = re.compile(_EPOCH + rb" [0-9]{1,10}\n?")
_LAST_SUCCESS = re.compile(_EPOCH + rb"\n?")


def _instant(folder: Path, name: str, pattern: re.Pattern[bytes]) -> str | None:
    try:
        data = read_capped(folder, name, SIZE_MAX)
    except CronFileError:
        return None
    found = pattern.fullmatch(data)
    if found is None:
        return None
    epoch = float(found.group(1))
    if not 0 <= epoch < EPOCH_MAX:
        return None
    return datetime.fromtimestamp(epoch, TZ).isoformat()


def read_ticker(folder: Path) -> dict:
    return {"heartbeat_at": _instant(folder, "ticker_heartbeat", _HEARTBEAT),
            "last_success_at": _instant(folder, "ticker_last_success", _LAST_SUCCESS)}
