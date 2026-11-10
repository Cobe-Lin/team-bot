"""extensions replace specs

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-07 20:10:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The spec market is gone: drop spec drafts, the spec-writer system bot
    # (with its DMs) and the spec tables.
    op.execute(
        "DELETE FROM messages WHERE kind = 'draft' AND json_extract(meta, '$.draft_type') = 'spec'"
    )
    op.execute(
        "DELETE FROM chats WHERE kind = 'dm' AND id IN ("
        "SELECT chat_id FROM chat_members WHERE bot_id IN ("
        "SELECT id FROM bots WHERE system_kind = 'spec_writer'))"
    )
    op.execute(
        "DELETE FROM chat_members WHERE bot_id IN "
        "(SELECT id FROM bots WHERE system_kind = 'spec_writer')"
    )
    op.execute("DELETE FROM bots WHERE system_kind = 'spec_writer'")
    op.drop_table("bot_specs")
    with op.batch_alter_table("specs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_specs_owner_id"))
        batch_op.drop_index(batch_op.f("ix_specs_category"))
    op.drop_table("specs")

    op.create_table(
        "extensions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=1024), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=True),
        sa.Column("preset_key", sa.String(length=64), nullable=True),
        sa.Column("forked_from_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["forked_from_id"],
            ["extensions.id"],
            name=op.f("fk_extensions_forked_from_id_extensions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_extensions_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extensions")),
        sa.UniqueConstraint("preset_key", name=op.f("uq_extensions_preset_key")),
    )
    with op.batch_alter_table("extensions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_extensions_owner_id"), ["owner_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_extensions_category"), ["category"], unique=False)

    op.create_table(
        "bot_extensions",
        sa.Column("bot_id", sa.Integer(), nullable=False),
        sa.Column("extension_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_bot_extensions_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["extension_id"],
            ["extensions.id"],
            name=op.f("fk_bot_extensions_extension_id_extensions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("bot_id", "extension_id", name=op.f("pk_bot_extensions")),
    )

    op.create_table(
        "skill_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("log", sa.Text(), nullable=False),
        sa.Column("draft_dir", sa.String(length=255), nullable=True),
        sa.Column("extension_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["extension_id"],
            ["extensions.id"],
            name=op.f("fk_skill_jobs_extension_id_extensions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_skill_jobs_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_jobs")),
    )
    with op.batch_alter_table("skill_jobs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_skill_jobs_owner_id"), ["owner_id"], unique=False)


def downgrade() -> None:
    raise NotImplementedError("the spec market cannot be restored")
