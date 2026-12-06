"""tâche née d'un message : tasks.origin_message_id et tasks.origin_message_ref (ADR-025 D12)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Native ALTER TABLE ... ADD COLUMN, deliberately not batch mode (same method as 0006): batch
    # copies `tasks` and drops the old table, which with foreign keys on deletes the rows of
    # task_dependencies, task_comments and task_history (ON DELETE CASCADE). `inline_references`
    # is required for a foreign key on an added SQLite column. Every existing row gets NULL: no
    # past task came from an indexed message. The model declares the key without `ondelete`
    # (see models.Task.follows_id).
    op.add_column(
        "tasks",
        sa.Column(
            "origin_message_id",
            sa.Integer(),
            sa.ForeignKey("conversation_messages.id", ondelete="SET NULL"),
        ),
        inline_references=True,
    )
    op.create_index("ix_tasks_origin_message_id", "tasks", ["origin_message_id"])
    # The stable reference (`claude-session:<s>/<m>`…), set once by conversations.to_task and
    # checked there against a per-source pattern; no CHECK: SQLite cannot express it and changing
    # one later would need a table rebuild.
    op.add_column("tasks", sa.Column("origin_message_ref", sa.String(200)))


def downgrade() -> None:
    # The index before its column: SQLite refuses to drop an indexed column. The links are lost;
    # `origin` keeps the same reference (set at creation), tasks and their history are untouched.
    op.drop_column("tasks", "origin_message_ref")
    op.drop_index("ix_tasks_origin_message_id", table_name="tasks")
    op.drop_column("tasks", "origin_message_id")
