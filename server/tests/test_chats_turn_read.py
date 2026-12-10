"""The reading of the rows of a turn, shared by the wait and the gestures (plan lot 2 PR 4b, T2).

Pages from the start cursor to an empty page; a page of rows with nowhere to go on, or more
pages than the bound, is not attributable (`None`); gateway errors and refusals are left to the
caller; `going` stops the reading between two pages.
"""

import asyncio

import pytest
from worker_support import BODY, assistant_row, user_row

from nexus.chats import gateway_shapes as shapes
from nexus.chats import turn_read
from nexus.chats.gateway_cli import GatewayError
from nexus.chats.gateway_client import RpcRefused
from nexus.chats.turn_rows import Conclusion


class Conn:
    """`session.transcript` over canned pages; records the cursors asked."""

    def __init__(self, *pages):
        self.pages = list(pages)
        self.cursors: list = []

    async def call(self, method, params):
        assert method == "session.transcript"
        self.cursors.append(params.get("cursor"))
        found = self.pages.pop(0)
        if isinstance(found, BaseException):
            raise found
        return found


def page(rows, nxt, reset=False) -> dict:
    return {"rows": rows, "next_cursor": nxt, "reset": reset}


def read(conn, cursor="0", **kwargs):
    return asyncio.run(turn_read.read_rows(conn, "live-1", cursor, **kwargs))


def test_it_reads_to_an_empty_page_from_the_cursor():
    conn = Conn(page([user_row(1)], "1"), page([assistant_row(2, "a")], "2"), page([], "2"))
    pages = read(conn, "0")
    assert conn.cursors == ["0", "1", "2"]
    assert [len(p.rows) for p in pages] == [1, 1, 0]


def test_a_first_page_without_a_cursor_is_asked_without_one():
    conn = Conn(page([], None))
    assert len(read(conn, None)) == 1
    assert conn.cursors == [None]


def test_a_page_of_rows_with_no_next_cursor_is_not_attributable():
    assert read(Conn(page([user_row(1)], None))) is None


def test_more_pages_than_the_bound_is_not_attributable():
    conn = Conn(*[page([user_row(i)], str(i)) for i in range(1, 6)])
    assert read(conn, pages_max=3) is None
    assert len(conn.cursors) == 3


def test_going_stops_the_reading_between_two_pages():
    seen = []

    def going() -> bool:
        seen.append(1)
        return len(seen) < 2

    conn = Conn(page([user_row(1)], "1"), page([assistant_row(2, "a")], "2"))
    pages = read(conn, going=going)
    assert len(pages) == 1 and len(conn.cursors) == 1


@pytest.mark.parametrize("error", [GatewayError("gateway_timeout"), RpcRefused("not_found")])
def test_errors_are_left_to_the_caller(error):
    with pytest.raises(type(error)):
        read(Conn(error))


def test_a_page_off_the_contract_is_a_protocol_error():
    with pytest.raises(GatewayError) as caught:
        read(Conn({"rows": "x"}))
    assert caught.value.code == "gateway_protocol"


def receipt(outcome="completed") -> shapes.Receipt:
    return shapes.Receipt(status="terminal", outcome=outcome, execution_generation=1)


def test_the_conclusion_of_an_attributable_turn():
    pages = [shapes.Page(rows=(user_row(1, BODY), assistant_row(2, "ok")),
                         next_cursor="2", reset=False)]
    done = turn_read.conclusion(receipt(), pages, BODY)
    assert (done.state, done.code, done.user_row_id) == ("answered", None, 1)
    assert [reply.row_id for reply in done.replies] == [2]


def test_an_unattributable_turn_stores_nothing():
    assert turn_read.conclusion(receipt(), None, BODY) == Conclusion(
        "unknown", "foreign_rows", None, ())
    pages = [shapes.Page(rows=(user_row(1, "autre"),), next_cursor="1", reset=False)]
    assert turn_read.conclusion(receipt(), pages, BODY).code == "foreign_rows"
