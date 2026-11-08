"""chat context

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-08 18:00:00

Adds where a bot's conversation starts (moved by "new topic") and a digest of
the persona its native session was started with, so a changed persona or
engine can be carried into the existing conversation.
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.add_column(
            sa.Column("context_start", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("driver_prompt", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.drop_column("driver_prompt")
        batch.drop_column("context_start")
