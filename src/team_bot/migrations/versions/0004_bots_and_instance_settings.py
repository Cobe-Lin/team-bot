"""bots and instance settings

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-07 16:55:27.875698
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instance_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.LargeBinary(), nullable=False),
        sa.Column("secret", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_instance_settings")),
    )
    op.create_table(
        "bots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("harness", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("effort", sa.String(length=32), nullable=True),
        sa.Column("encrypted_api_key", sa.LargeBinary(), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("encrypted_smtp", sa.LargeBinary(), nullable=True),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("allow_reference", sa.Boolean(), nullable=False),
        sa.Column("forked_from_id", sa.Integer(), nullable=True),
        sa.Column("system_kind", sa.String(length=32), nullable=True),
        sa.Column("danger_config", sa.JSON(), nullable=False),
        sa.Column("avatar_file", sa.String(length=128), nullable=True),
        sa.Column("avatar_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["forked_from_id"],
            ["bots.id"],
            name=op.f("fk_bots_forked_from_id_bots"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_bots_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bots")),
        sa.UniqueConstraint("system_kind", name=op.f("uq_bots_system_kind")),
    )
    with op.batch_alter_table("bots", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_bots_owner_id"), ["owner_id"], unique=False)

    op.create_table(
        "bot_specs",
        sa.Column("bot_id", sa.Integer(), nullable=False),
        sa.Column("spec_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_bot_specs_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["spec_id"], ["specs.id"], name=op.f("fk_bot_specs_spec_id_specs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("bot_id", "spec_id", name=op.f("pk_bot_specs")),
    )
    op.create_table(
        "bot_env_bindings",
        sa.Column("bot_id", sa.Integer(), nullable=False),
        sa.Column("env_var_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_bot_env_bindings_bot_id_bots"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["env_var_id"],
            ["env_vars.id"],
            name=op.f("fk_bot_env_bindings_env_var_id_env_vars"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("bot_id", "env_var_id", name=op.f("pk_bot_env_bindings")),
    )


def downgrade() -> None:
    op.drop_table("bot_env_bindings")
    op.drop_table("bot_specs")
    with op.batch_alter_table("bots", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_bots_owner_id"))

    op.drop_table("bots")
    op.drop_table("instance_settings")
