"""What one pass reads of Hermes `state.db` (plan PR 6 §5, P3, P10, P11): pure.

One cursor row covers the id range `[window_from_id, last_row_id]`. A pass reads forward in
`(after, upto]`, then catches up below the range in `[start, window_from)`, by decreasing id.
The cursor starts again when it is missing, when the list of sources changed (its digest) or
when `state.db` itself was replaced (its `file_id`: then the Hermes rows of the index go
first, since an id may now name another message). Ids behind the cursor never reset it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol


class _Cursor(Protocol):
    file_id: str | None
    head_sha256: str | None
    last_row_id: int | None
    window_from_id: int | None


@dataclass(frozen=True)
class HermesPlan:
    after: int  # read forward the ids above this one...
    upto: int  # ...up to this one included
    window_from: int  # the lowest id covered so far
    catch_up: tuple[int, int] | None  # (start, below): read [start, below) by decreasing id
    reset: bool = False  # drop the Hermes rows of the index first (`db_replaced`)
    behind: bool = False  # the highest id is below the cursor (`ids_behind`)


def sources_digest(sources: Iterable[str]) -> str:
    return hashlib.sha256(
        ("hermes-sources-v1:" + ",".join(sorted(sources))).encode("ascii")).hexdigest()


def plan_hermes(cursor: _Cursor | None, *, file_id: str, digest: str, start_id: int | None,
                max_id: int) -> HermesPlan:
    """`start_id`: the first id in the window (None: none); `max_id`: the horizon (0: empty)."""
    if cursor is None or cursor.last_row_id is None or cursor.head_sha256 != digest \
            or cursor.file_id != file_id:
        reset = cursor is not None and cursor.file_id != file_id
        if start_id is None:
            return HermesPlan(max_id, max_id, max_id + 1, None, reset)
        return HermesPlan(start_id - 1, max_id, start_id, None, reset)
    last = cursor.last_row_id
    window_from = cursor.window_from_id if cursor.window_from_id is not None else last + 1
    catch_up = (start_id, window_from) if start_id is not None and start_id < window_from \
        else None
    return HermesPlan(last, max(max_id, last), window_from, catch_up, False, max_id < last)
