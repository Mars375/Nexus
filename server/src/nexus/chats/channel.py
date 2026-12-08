"""The state of the `hermes-gateway` channel, checked by `attach` (plan lot 2 PR 3, G12).

`GET /api/chat-channels` runs at most one `attach` every `PROBE_SECONDS`, in the request's
thread, and one at a time: a request that finds a check running serves the last state (or
none: `pending`). `attach` only, never a WebSocket (cadrage §4.8: no `runtime.describe` for a
display). The `Attach` obtained is dropped at once: only a state, a fixed code and an instant
are kept. No check runs in the background: nobody looking, no `attach`.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from time import monotonic

from nexus.chats import gateway_cli
from nexus.clock import now

PROBE_SECONDS = 60.0
STATES = {"gateway_outdated": "outdated", "gateway_incompatible": "incompatible"}


@dataclass(frozen=True)
class ChannelState:
    state: str  # ok, unavailable, outdated, incompatible
    code: str | None
    last_check_at: datetime


class ChannelProbe:
    """Kept in `app.state.chat_channel`; the settings are read on each call (they may change
    after `create_app`)."""

    def __init__(self) -> None:
        self._running = threading.Lock()
        self._last: ChannelState | None = None
        # When the last check ended, on the monotonic clock: `now()` is Europe/Paris, and two
        # aware instants of one zone subtract without their change of offset.
        self._checked_at: float | None = None

    def read(self, settings) -> ChannelState | None:
        """The current state, checked again when the last check is a minute old; None while a
        first check is running elsewhere."""
        if not self._running.acquire(blocking=False):
            return self._last
        try:
            last = self._last
            if last is not None and monotonic() - self._checked_at < PROBE_SECONDS:
                return last
            state, code = check(settings)
            self._last = ChannelState(state, code, now())
            self._checked_at = monotonic()
            return self._last
        finally:
            self._running.release()


def check(settings) -> tuple[str, str | None]:
    """One `attach`; its result is dropped (the ticket was never kept)."""
    code = None
    try:
        gateway_cli.attach(settings)
    except gateway_cli.GatewayError as error:
        code = error.code
    if code is None:
        return "ok", None
    return STATES.get(code, "unavailable"), code
