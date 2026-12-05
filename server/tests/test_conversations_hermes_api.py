"""Hermes through the API after a real pass (plan PR 6, tasks 9 and 10; cases 9, 44 to 46):
what is listed, what is logged, and what never reaches `nexus.db` or a backup."""

import logging
import uuid
from dataclasses import replace
from datetime import timedelta

import pytest
from claude_sessions_support import NOW
from conftest import ActorClient, tailscale_json
from hermes_db_support import HermesDb

from nexus.app import create_app
from nexus.config import Settings


def marker() -> str:
    return "zq" + uuid.uuid4().hex[:10]


@pytest.fixture
def base(tmp_path):
    made = HermesDb(tmp_path)
    yield made
    made.release()


def app(tmp_path, **settings):
    return ActorClient(create_app(Settings(data_dir=tmp_path / "data", **settings),
                                  nodes_runner=tailscale_json))


def test_a_read_hermes_session_is_listed_with_its_channel_and_reference(tmp_path, base,
                                                                         caplog):
    hidden = marker()
    session = base.session(title=f"Titre {hidden}", cwd=f"F:\\Projet\\{hidden}")
    base.message(session, "user", f"question {hidden}", NOW - timedelta(hours=1))
    base.message(session, "assistant", f"réponse {hidden}", NOW - timedelta(minutes=59))
    caplog.set_level(logging.DEBUG)
    with app(tmp_path, conv_hermes_db=base.path) as client:
        client.app.state.conversations.tick(NOW)

        listed = client.get("/api/conversations", params={"source": "hermes"}).json()
        (conversation,) = listed["conversations"]
        assert (conversation["channel"], conversation["external_ref"]) == (
            "cli", f"hermes-session:{session}")
        messages = client.get(f"/api/conversations/{conversation['id']}/messages").json()
        assert [m["author"] for m in messages["messages"]] == ["unknown", "helios"]

        conversations = client.app.state.conversations
        conversations.settings = replace(conversations.settings, conv_hermes_db=None)
        assert client.get("/api/conversations", params={"source": "hermes"}).json()[
            "conversations"] == []

    for leak in (hidden, session, str(base.path), str(tmp_path)):
        assert leak not in caplog.text, leak
