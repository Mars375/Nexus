"""The two counters of the chat worker (plan lot 2 PR 3d-iii, 4b-ii): the slots of the waits and
the `attach` calls in their threads, both shared by the sender, the waits and the gestures."""

from __future__ import annotations

import threading

from nexus.chats.store import CAPACITY  # noqa: F401 - the slots are sized by it


class Slots:
    """The connections of wait: `size` at most, taken and given back on the event loop."""

    def __init__(self, size: int = CAPACITY) -> None:
        self.size = size
        self.free = size

    def take(self) -> bool:
        if self.free == 0:
            return False
        self.free -= 1
        return True

    def release(self) -> None:
        if self.free >= self.size:
            raise ValueError("emplacement rendu deux fois")
        self.free += 1


class Attaching:
    """The `attach` calls in their threads: `stop` closes the door, then waits for the end of
    those that started (a task cancelled on the event loop does not stop its thread)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._running = 0
        self._closed = False

    def enter(self) -> bool:
        with self._cond:
            if self._closed:
                return False
            self._running += 1
            return True

    def leave(self) -> None:
        with self._cond:
            self._running -= 1
            self._cond.notify_all()

    def close(self) -> None:
        """Shut the door now, without waiting: no `attach` starts after this."""
        with self._cond:
            self._closed = True

    def close_and_wait(self, timeout: float) -> bool:
        with self._cond:
            self._closed = True
            return self._cond.wait_for(lambda: self._running == 0, timeout)
