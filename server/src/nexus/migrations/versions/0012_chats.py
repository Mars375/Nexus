"""chat natif : chat_threads, chat_messages, FTS5 chat_fts et ses déclencheurs (ADR-027, PR 1)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

# Frozen copy of nexus.chats.models: a migration never follows later changes of the model.
DIRECTIONS = ("out", "in")
STATES = (
    "queued", "submitting", "admitted", "answered", "failed", "failed_after_submit",
    "unknown", "cancelled", "lost", "abandoned", "received",
)
PENDING = ("queued", "submitting", "admitted", "unknown")
TS = sa.String(length=40)  # AwareDateTime: ISO-8601 UTC
FTS_PROBE = "CREATE VIRTUAL TABLE temp.nexus_fts5_probe USING fts5(x)"
NO_FTS5 = "SQLite sans FTS5"

FTS = (
    "CREATE VIRTUAL TABLE chat_fts USING fts5("
    "body, content='chat_messages', content_rowid='id', "
    "tokenize='unicode61 remove_diacritics 2')"
)
TRIGGERS = {
    "chat_messages_ai": (
        "AFTER INSERT ON chat_messages BEGIN "
        "INSERT INTO chat_fts(rowid, body) VALUES (new.id, new.body); END"
    ),
    "chat_messages_ad": (
        "AFTER DELETE ON chat_messages BEGIN "
        "INSERT INTO chat_fts(chat_fts, rowid, body) VALUES ('delete', old.id, old.body); END"
    ),
    # The body is what was sent (spec §5.3): never rewritten. This also keeps chat_fts in step
    # without an AFTER UPDATE trigger, which would rewrite the FTS row on every state change.
    "chat_messages_body_immutable": (
        "BEFORE UPDATE OF body ON chat_messages WHEN new.body IS NOT old.body BEGIN "
        "SELECT RAISE(ABORT, 'chat_body_immutable'); END"
    ),
}
# An incoming message never holds the thread; an outgoing one has its key, answers nothing and
# is never cut (M4).
SHAPE = (
    "(direction = 'in' AND state = 'received' AND client_key IS NULL AND admission_id IS NULL)"
    " OR (direction = 'out' AND state <> 'received' AND client_key IS NOT NULL"
    " AND in_reply_to IS NULL AND truncated = 0)"
)


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _require_fts5() -> None:
    # First, before any creation: SQLite DDL is not transactional under Alembic
    # (`transactional_ddl` is False), so a table created before a failure would stay.
    bind = op.get_bind()
    try:
        bind.exec_driver_sql(FTS_PROBE)
    except sa.exc.OperationalError:
        raise RuntimeError(NO_FTS5) from None
    bind.exec_driver_sql("DROP TABLE temp.nexus_fts5_probe")


def upgrade() -> None:
    _require_fts5()
    op.create_table(
        "chat_threads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("channel", sa.String(32), nullable=False),
        sa.Column("agent", sa.String(32), nullable=False),
        sa.Column("title", sa.String(200)),
        sa.Column("created_by", sa.String(32), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("last_message_at", TS, nullable=False),  # created_at at creation (M3)
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("hermes_session_id", sa.String(128)),
        sa.Column("hermes_profile", sa.String(64)),
        sa.Column("transcript_cursor", sa.String(512)),
        sa.UniqueConstraint("hermes_session_id", name="uq_chat_threads_hermes_session_id"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_chat_threads_last_message_at", "chat_threads",
                    ["last_message_at", "id"])
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("thread_id", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("author", sa.String(32), nullable=False),
        sa.Column("at", TS, nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("redacted", sa.Boolean(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("state_code", sa.String(32)),
        sa.Column("client_key", sa.String(64)),
        sa.Column("in_reply_to", sa.Integer()),
        sa.Column("admission_id", sa.String(128)),
        sa.Column("hermes_row_id", sa.Integer()),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("submitted_at", TS),
        sa.Column("admitted_at", TS),
        sa.Column("settled_at", TS),
        sa.ForeignKeyConstraint(["thread_id"], ["chat_threads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["in_reply_to"], ["chat_messages.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("thread_id", "client_key",
                            name="uq_chat_messages_thread_id_client_key"),
        sa.UniqueConstraint("thread_id", "hermes_row_id",
                            name="uq_chat_messages_thread_id_hermes_row_id"),
        sa.CheckConstraint(f"direction IN ({_in_list(DIRECTIONS)})",
                           name="ck_chat_messages_direction"),
        sa.CheckConstraint(f"state IN ({_in_list(STATES)})", name="ck_chat_messages_state"),
        # `length()` stops at the first NUL: `instr` keeps a NUL from hiding a longer body.
        sa.CheckConstraint("length(body) BETWEEN 1 AND 16000 AND instr(body, char(0)) = 0",
                           name="ck_chat_messages_body"),
        sa.CheckConstraint(SHAPE, name="ck_chat_messages_direction_shape"),
        sa.CheckConstraint("client_key IS NULL OR length(client_key) BETWEEN 8 AND 64",
                           name="ck_chat_messages_client_key"),
        sa.CheckConstraint("admission_id IS NULL OR length(admission_id) BETWEEN 1 AND 128",
                           name="ck_chat_messages_admission_id"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_chat_messages_thread_id_at", "chat_messages",
                    ["thread_id", "at", "id"])
    op.create_index("ix_chat_messages_in_reply_to", "chat_messages", ["in_reply_to"])
    # One outgoing message in progress per thread, held by the database (M10).
    op.create_index(
        "uq_chat_messages_one_pending", "chat_messages", ["thread_id"], unique=True,
        sqlite_where=sa.text(f"direction = 'out' AND state IN ({_in_list(PENDING)})"),
    )
    op.execute(FTS)
    for name, body in TRIGGERS.items():
        op.execute(f"CREATE TRIGGER {name} {body}")
    _resume_message_ids()


# A reference is never handed out twice, even across a downgrade then an upgrade: the
# downgrade keeps the counters of both tables in sqlite_sequence (DROP TABLE removes them),
# and the upgrade also starts above every `nx-chatmsg-<n>` a task holds.
SEQUENCES = ("chat_threads", "chat_messages")


def _seq(name: str) -> int:
    found = op.get_bind().exec_driver_sql(
        "SELECT max(seq) FROM sqlite_sequence WHERE name = ?", (name,)).scalar()
    return found or 0


def _set_seq(name: str, value: int) -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("DELETE FROM sqlite_sequence WHERE name = ?", (name,))
    if value:
        bind.exec_driver_sql("INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                             (name, value))


def _resume_message_ids() -> None:
    held = op.get_bind().exec_driver_sql(
        "SELECT max(CAST(substr(origin_message_ref, 12) AS INTEGER)) FROM tasks "
        "WHERE origin_message_ref GLOB 'nx-chatmsg-[1-9]*'"
    ).scalar() or 0
    _set_seq("chat_messages", max(_seq("chat_messages"), held))


def downgrade() -> None:
    # Destructive, as 0008 (M14): the chats are lost; the start-up copy and the backups keep
    # them; tasks keep their `nx-chatmsg-` references (no foreign key).
    for name in TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TABLE chat_fts")  # its shadow tables go with it
    op.drop_index("uq_chat_messages_one_pending", table_name="chat_messages")
    op.drop_index("ix_chat_messages_in_reply_to", table_name="chat_messages")
    op.drop_index("ix_chat_messages_thread_id_at", table_name="chat_messages")
    op.drop_index("ix_chat_threads_last_message_at", table_name="chat_threads")
    kept = {name: _seq(name) for name in SEQUENCES}
    # Child before parent: the migration engine has foreign_keys=ON.
    op.drop_table("chat_messages")
    op.drop_table("chat_threads")
    for name, value in kept.items():
        _set_seq(name, value)
