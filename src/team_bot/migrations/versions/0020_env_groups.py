"""env groups

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-10 12:00:00

Env vars can share a group name, and bots and group-chat members can bind a
whole group, which then follows variables added to or removed from it.
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("env_vars") as batch:
        batch.add_column(sa.Column("group_name", sa.String(64), nullable=False, server_default=""))
    with op.batch_alter_table("bots") as batch:
        batch.add_column(sa.Column("env_groups", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("chat_members") as batch:
        batch.add_column(sa.Column("env_groups", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.drop_column("env_groups")
    with op.batch_alter_table("bots") as batch:
        batch.drop_column("env_groups")
    with op.batch_alter_table("env_vars") as batch:
        batch.drop_column("group_name")
