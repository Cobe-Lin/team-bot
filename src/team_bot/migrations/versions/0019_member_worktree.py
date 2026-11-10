"""member worktree

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-10 10:00:00

A bot in a group can work in its own git worktrees of its repos.
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.add_column(
            sa.Column("worktree", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.drop_column("worktree")
