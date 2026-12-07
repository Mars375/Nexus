"""Models of the native chat (ADR-027): metadata, references, ORM round trip and the lists."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from nexus import migrate
from nexus.chats import models
from nexus.chats.models import ChatMessage, ChatThread
from nexus.clock import TZ
from nexus.conversations import refs
from nexus.db import Base, make_engine

AT = datetime(2026, 12, 7, 9, tzinfo=UTC)


def test_the_chat_tables_are_registered_on_the_metadata():
    import nexus.models  # noqa: F401

    tables = set(Base.metadata.tables)
    assert {"chat_threads", "chat_messages"} <= tables
    assert not tables & models.FTS_TABLES


def test_refs():
    assert ChatThread(id=7).ref == "nx-chat-7"
    assert ChatMessage(id=12).ref == "nx-chatmsg-12"
    assert refs.parse_chat_message_ref(ChatMessage(id=12).ref) == 12


def test_final_and_pending_partition_the_states():
    assert set(models.FINAL) | set(models.PENDING) == set(models.STATES)
    assert not set(models.FINAL) & set(models.PENDING)
    assert "received" not in models.PENDING
    assert len(models.STATES) == len(set(models.STATES)) == 11


@pytest.fixture
def session(settings):
    settings.data_dir.mkdir(parents=True)
    migrate.upgrade(settings.db_url)
    engine = make_engine(settings.db_url)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def thread(**extra) -> ChatThread:
    return ChatThread(**({"channel": "hermes-gateway", "agent": "helios", "created_by": "loic",
                          "created_at": AT, "last_message_at": AT, "message_count": 0} | extra))


def outgoing(thread_id: int, **extra) -> ChatMessage:
    return ChatMessage(**({
        "thread_id": thread_id, "direction": "out", "author": "loic", "at": AT,
        "body": "bonjour", "redacted": False, "truncated": False, "state": "queued",
        "client_key": "k" * 16, "created_at": AT,
    } | extra))


def test_the_orm_writes_and_reads_back_a_thread_and_its_messages(session):
    chat = thread(title="Échéance")
    session.add(chat)
    session.flush()
    sent = outgoing(chat.id, state="answered", settled_at=AT)
    session.add(sent)
    session.flush()
    session.add(ChatMessage(
        thread_id=chat.id, direction="in", author="helios", at=AT, body="salut",
        redacted=True, truncated=True, state="received", in_reply_to=sent.id, hermes_row_id=3,
        created_at=AT,
    ))
    session.commit()
    session.expire_all()

    rows = session.scalars(select(ChatMessage).order_by(ChatMessage.id)).all()
    assert [m.direction for m in rows] == ["out", "in"]
    assert rows[1].in_reply_to == sent.id and rows[1].redacted is True
    assert rows[1].truncated is True and rows[0].truncated is False
    assert rows[0].at.tzinfo == TZ and rows[0].at == AT
    assert rows[0].ref == f"nx-chatmsg-{sent.id}"
    assert session.get(ChatThread, chat.id).last_message_at == AT


def test_an_instant_without_zone_is_refused(session):
    with pytest.raises(StatementError):
        session.add(thread(created_at=datetime(2026, 12, 7, 9)))
        session.flush()


def test_a_second_pending_message_is_refused_through_the_orm_too(session):
    chat = thread()
    session.add(chat)
    session.flush()
    session.add(outgoing(chat.id))
    session.flush()
    session.add(outgoing(chat.id, client_key="j" * 16, state="submitting"))
    with pytest.raises(IntegrityError):
        session.flush()
