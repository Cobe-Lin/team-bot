"""pending replies

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-08 21:00:00

Remembers, per bot member, other bots' replies that were still streaming when
the bot's turn passed them, so the finished text reaches it on a later turn.
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.add_column(sa.Column("pending_ids", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("chat_members") as batch:
        batch.drop_column("pending_ids")
