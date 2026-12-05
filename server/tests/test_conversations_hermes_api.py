"""Hermes through the API after a real pass (plan PR 6, tasks 9 and 10; cases 9, 44 to 46):
what is listed, what is logged, and what never reaches `nexus.db` or a backup."""

import logging
import uuid
from dataclasses import replace
from datetime import timedelta

import pytest
from claude_sessions_support import NOW, raw_bytes
from conftest import ActorClient, tailscale_json
from hermes_db_support import HermesDb, fake_secret

from nexus import backup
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


def test_trap_columns_and_secrets_never_reach_the_index_nor_a_backup(tmp_path, base):
    trap, body_mark = marker(), marker()
    secret = fake_secret()
    session = base.session(title=f"titre {secret}", cwd=f"F:\{secret}", trap=trap)
    base.message(session, "user", f"{body_mark} jeton {secret}", NOW - timedelta(hours=1),
                 trap=trap)
    base.message(session, "assistant", f"{body_mark} réponse", NOW - timedelta(minutes=59),
                 trap=trap)
    with app(tmp_path, conv_hermes_db=base.path) as client:
        client.app.state.conversations.tick(NOW)
        settings = client.app.state.settings
        assert client.get("/api/conversation-sources").json()["sources"][2]["messages"] == 2

        data = raw_bytes(settings.db_path)
        for leak in (trap, secret, "ghp_"):
            assert leak.encode() not in data, leak
        assert body_mark.encode() in data  # the bodies themselves are indexed
        found = client.get("/api/conversations/search", params={"q": "ghp_"}).json()
        assert found["hits"] == []
        listed = client.get("/api/conversations", params={"source": "hermes"}).json()
        (conversation,) = listed["conversations"]
        assert "[REDACTED]" in conversation["title"] and secret not in conversation["workspace"]

        copy = backup.backup(settings.db_path, settings.backup_dir, keep=3)

    assert body_mark.encode() not in copy.read_bytes()
    assert trap.encode() not in copy.read_bytes()
