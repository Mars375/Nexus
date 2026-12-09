"""A restart of Nexus with messages still waiting (plan lot 2 PR 2, N20; cases 61 to 63): every
`queued` becomes `failed` `restart_not_sent` before the first request, nothing else moves."""

import logging

import pytest
from chats_support import chat_settings, forbid_processes, new_thread, seed_out, send
from conftest import ActorClient, tailscale_json
from sqlalchemy import text

from nexus.app import create_app
from nexus.chats.settings import ChatSettings

STATES = [("queued", None), ("submitting", None), ("admitted", None),
          ("unknown", "reply_timeout"), ("failed", "gateway_down"), ("answered", None)]
COLUMNS = "id, thread_id, state, state_code, settled_at"


@pytest.fixture(autouse=True)
def no_process(monkeypatch):
    forbid_processes(monkeypatch)


def started(settings):
    return ActorClient(create_app(settings, nodes_runner=tailscale_json))


def rows(client) -> dict[int, tuple]:
    with client.app.state.sessionmaker() as session:
        found = session.execute(text(f"SELECT {COLUMNS} FROM chat_messages")).all()
    return {row[0]: tuple(row[1:]) for row in found}


def seeded(settings) -> tuple[dict[str, int], dict[int, tuple]]:
    made = {}
    with started(settings) as client:
        for state, code in STATES:
            made[state] = seed_out(client, new_thread(client), state, code=code)
        made["in"] = seed_out(client, new_thread(client), "received", direction="in")
        with client.app.state.sessionmaker.begin() as session:  # the start cursor of the turn
            session.execute(text("UPDATE chat_threads SET transcript_cursor = 'c-depart' WHERE id "
                                 "= (SELECT thread_id FROM chat_messages WHERE id = :id)"),
                            {"id": made["submitting"]})
        before = rows(client)
    return made, before


def cursor_and_admission(client, message_id) -> tuple:
    with client.app.state.sessionmaker() as session:
        return tuple(session.execute(text(
            "SELECT t.transcript_cursor, m.admission_id FROM chat_messages m "
            "JOIN chat_threads t ON t.id = m.thread_id WHERE m.id = :id"),
            {"id": message_id}).one())


@pytest.mark.parametrize("channel", [True, False], ids=["on", "off"])
def test_a_restart_settles_what_never_finished_leaving(tmp_path, caplog, channel):
    # Cases 61 and C23: `queued` never left (failed); `submitting` may have (unknown, G17).
    settings = chat_settings(tmp_path)
    made, before = seeded(settings)
    if not channel:
        settings = chat_settings(tmp_path, chats=ChatSettings())
    with caplog.at_level(logging.INFO, logger="nexus.chats"), started(settings) as client:
        after = rows(client)
        queued, submitting = made["queued"], made["submitting"]
        thread, state, code, settled_at = after[queued]
        assert (state, code) == ("failed", "restart_not_sent") and settled_at is not None
        assert after[submitting][1:] == ("unknown", "restart_in_flight", None)
        assert cursor_and_admission(client, submitting) == ("c-depart", None)
        moved = (queued, submitting)
        assert {k: v for k, v in after.items() if k not in moved} == \
            {k: v for k, v in before.items() if k not in moved}
        if channel:
            assert send(client, f"nx-chat-{thread}", "de nouveau").status_code == 202
            held = f"nx-chat-{after[submitting][0]}"
            res = send(client, held, "de nouveau")
            assert (res.status_code, res.json()["detail"]["code"]) == (409, "turn_unsettled")
    lines = [r.getMessage() for r in caplog.records if r.name == "nexus.chats"]
    assert lines == ["chat : messages en file non envoyés au démarrage, passés failed "
                     "(restart_not_sent) : 1",
                     "chat : messages en cours d'envoi au démarrage, passés unknown "
                     "(restart_in_flight) : 1"]


def test_the_first_request_already_sees_it(tmp_path):
    settings = chat_settings(tmp_path)
    made, _ = seeded(settings)
    with started(settings) as client:
        res = client.get(f"/api/chats/messages/nx-chatmsg-{made['queued']}")
        assert (res.json()["state"], res.json()["state_code"]) == ("failed", "restart_not_sent")


def test_a_second_restart_changes_nothing(tmp_path, caplog):
    settings = chat_settings(tmp_path)
    seeded(settings)
    with started(settings) as client:
        first = rows(client)
    with caplog.at_level(logging.INFO, logger="nexus.chats"), started(settings) as client:
        assert rows(client) == first
    assert not [r for r in caplog.records if r.name == "nexus.chats"]
