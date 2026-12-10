"""The retries of the hour, in memory (plan lot 2 PR 4a, H2).

A retry creates no row, so the 30 sends an hour (N10) would not see it: an interface that loops
on a message failing before its frame (a permanent code) would open a connection each time. Each
accepted retry is written here, and the rate counts "lines created in the hour plus retries of
the hour". The ledger is lost at a restart (it only stops a loop; the lines stay counted).

Two locks: `hold` orders a transaction that counts (a send, a retry) against another one, so the
count is exact; the other guards the list. The order is always `hold` first, then the database.
The instants are UTC and are recorded after the `commit` of the retry.
"""

from __future__ import annotations

import threading
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta

WINDOW = timedelta(hours=1)


class RetryLedger:
    def __init__(self) -> None:
        self._order = threading.Lock()
        self._guard = threading.Lock()
        self._at: list[datetime] = []

    def hold(self) -> AbstractContextManager[bool]:
        """Held around the transaction of a send or a retry, from its first write to the
        `record` that follows its `commit`."""
        return self._order

    def since(self, cutoff: datetime) -> list[datetime]:
        """The retries recorded strictly after `cutoff` (the same strict window as the lines)."""
        with self._guard:
            return [at for at in self._at if at > cutoff.astimezone(UTC)]

    def record(self, at: datetime) -> None:
        """One accepted retry, after its `commit`; the ones that left the window go."""
        at = at.astimezone(UTC)
        with self._guard:
            self._at = [old for old in self._at if old > at - WINDOW]
            self._at.append(at)
