"""The rows of a turn, read the same way by the wait and by the gestures (plan lot 2 PR 4b, T2).

`read_rows` reads `session.transcript` from the start cursor of the turn to an empty page;
`conclusion` turns what it read, with the terminal receipt, into the final write of the turn
(`turn_rows`, G11, G15). The errors of the gateway are left to the caller. Nothing received is
ever put in an exception or a log.
"""

from __future__ import annotations

from collections.abc import Callable

from nexus.chats import gateway_shapes as shapes
from nexus.chats.turn_rows import Conclusion, attribute, conclude

PAGES_MAX = 100


async def read_rows(conn, live_id: str, cursor: str | None, *, pages_max: int = PAGES_MAX,
                    going: Callable[[], bool] = lambda: True) -> list[shapes.Page] | None:
    """The pages from `cursor` to an empty one; None when the turn cannot be attributed (more
    pages than `pages_max`, or a page of rows with no next cursor). `going()` is asked before
    each page: when false the reading stops with the pages read (the caller looks at why)."""
    pages: list[shapes.Page] = []
    for _ in range(pages_max):
        if not going():
            return pages
        page = await shapes.transcript(conn, live_id, cursor)
        pages.append(page)
        if not page.rows:
            return pages
        if page.next_cursor is None:
            return None  # a page of rows with nowhere to go on: not attributable
        cursor = page.next_cursor
    return None  # more pages than the bound: not attributable either


def conclusion(received: shapes.Receipt, pages: list[shapes.Page] | None, body: str
               ) -> Conclusion:
    """The final write a terminal receipt and the rows lead to; `pages` None is ambiguous."""
    if pages is None:
        return Conclusion("unknown", "foreign_rows", None, ())
    return conclude(received, attribute(pages, body))
