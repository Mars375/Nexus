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
        # The last state and when it was seen, on the monotonic clock (`now()` is Europe/Paris,
        # and two aware instants of one zone subtract without their change of offset): one
        # pair under a short lock, so that `record` never waits for a running `attach`.
        self._seen: tuple[ChannelState, float] | None = None
        self._seen_lock = threading.Lock()

    def _last(self) -> tuple[ChannelState, float] | None:
        with self._seen_lock:
            return self._seen

    def record(self, code: str | None) -> None:
        """What the chat worker met opening a connection (None: it worked): the same cache and
        clock as a check (G12), so a failed send shows in the state of the channel."""
        state = "ok" if code is None else STATES.get(code, "unavailable")
        with self._seen_lock:
            self._seen = (ChannelState(state, code, now()), monotonic())

    def read(self, settings) -> ChannelState | None:
        """The current state, checked again when the last check is a minute old; None while a
        first check is running elsewhere."""
        if not self._running.acquire(blocking=False):
            seen = self._last()
            return None if seen is None else seen[0]
        try:
            seen = self._last()
            if seen is not None and monotonic() - seen[1] < PROBE_SECONDS:
                return seen[0]
            self.record(check(settings)[1])
            return self._last()[0]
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
