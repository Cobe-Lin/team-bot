"""repo clone

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-09 23:00:00

Repos added by remote address are cloned in the background.
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("repos") as batch:
        batch.add_column(sa.Column("url", sa.String(1024), nullable=True))
        batch.add_column(sa.Column("status", sa.String(16), nullable=False, server_default="ready"))
        batch.add_column(sa.Column("error", sa.String(1000), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("repos") as batch:
        batch.drop_column("error")
        batch.drop_column("status")
        batch.drop_column("url")
