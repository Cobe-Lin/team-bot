"""bot allow_edit

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-10 20:00:00

Lets the owner of a public bot allow other users to edit its persona,
runtime and mounted skills.
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("bots") as batch:
        batch.add_column(
            sa.Column("allow_edit", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("bots") as batch:
        batch.drop_column("allow_edit")
