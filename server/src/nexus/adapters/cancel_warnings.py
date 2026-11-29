"""Cancel failures, logged once per state change (#200), like the listeners' log in `serving`.

A cancel the executor cannot confirm is retried on every tick of the supervisor: the first
failure, or a change of its kind, is a WARNING; the same failure again is DEBUG. A message holds
fixed text, the run reference, a fixed marker path and a class name only, never the exception's
own text (it could carry a secret).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from nexus.adapters.base import RunInfo, StopUnconfirmed

log = logging.getLogger("nexus.runs")


class CancelWarnings:
    """run id -> the failure last logged for its cancel. Used under the registry's `tick_lock`."""

    def __init__(self) -> None:
        self._last: dict[int, tuple[str, ...]] = {}

    def __len__(self) -> int:
        return len(self._last)

    def failed(self, run: RunInfo, exc: Exception) -> None:
        if isinstance(exc, StopUnconfirmed):
            state: tuple[str, ...] = ("unconfirmed", exc.marker)
            message = (
                "annulation de %s en attente : arrêt du processus non confirmé depuis le "
                "redémarrage ; l'arrêter à la main, puis créer le fichier vide "
                "<NEXUS_DATA_DIR>/%s/%s"
            )
            args: tuple[str, ...] = (run.ref, exc.marker, run.ref)
        else:
            state = (type(exc).__name__,)
            message, args = "annulation de %s : %s", (run.ref, *state)
        level = logging.WARNING if self._last.get(run.run_id) != state else logging.DEBUG
        self._last[run.run_id] = state
        log.log(level, message, *args)

    def cleared(self, run_id: int) -> None:
        """The cancel went through (or the commit won): the next failure warns again."""
        self._last.pop(run_id, None)

    def keep_only(self, run_ids: Iterable[int]) -> None:
        """Forget the runs no longer handled by the supervisor (closed, or not cancelled)."""
        for gone in self._last.keys() - set(run_ids):
            del self._last[gone]
