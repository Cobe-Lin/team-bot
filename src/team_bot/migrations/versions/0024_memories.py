"""memories

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-22 20:40:00.000000

Adds persistent project-level memories (for group chats) and per-user
bot-level memories (for DMs), plus chat extraction cursor and member memory
digest tracking.
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("bot_id", sa.Integer(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="manual"),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_by_bot_id", sa.Integer(), nullable=True),
        sa.Column("source_chat_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_memories_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_memories_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_memories_bot_id_bots"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_memories_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_bot_id"],
            ["bots.id"],
            name=op.f("fk_memories_created_by_bot_id_bots"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_chat_id"],
            ["chats.id"],
            name=op.f("fk_memories_source_chat_id_chats"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memories")),
    )
    with op.batch_alter_table("memories", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_memories_project_id"), ["project_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_memories_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_memories_bot_id"), ["bot_id"], unique=False)
        batch_op.create_index("ix_memories_scope_project", ["scope", "project_id"], unique=False)
        batch_op.create_index(
            "ix_memories_scope_user_bot", ["scope", "user_id", "bot_id"], unique=False
        )

    with op.batch_alter_table("chats", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("memory_cursor", sa.Integer(), nullable=False, server_default="0")
        )

    with op.batch_alter_table("chat_members", schema=None) as batch_op:
        batch_op.add_column(sa.Column("memory_digest", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("chat_members", schema=None) as batch_op:
        batch_op.drop_column("memory_digest")

    with op.batch_alter_table("chats", schema=None) as batch_op:
        batch_op.drop_column("memory_cursor")

    with op.batch_alter_table("memories", schema=None) as batch_op:
        batch_op.drop_index("ix_memories_scope_user_bot")
        batch_op.drop_index("ix_memories_scope_project")
        batch_op.drop_index(batch_op.f("ix_memories_bot_id"))
        batch_op.drop_index(batch_op.f("ix_memories_user_id"))
        batch_op.drop_index(batch_op.f("ix_memories_project_id"))

    op.drop_table("memories")
