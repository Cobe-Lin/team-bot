"""extension components

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-10 18:00:00

Records what each skill or plugin contains (skills, commands, sub-agents, MCP
servers, ...), which decides the harnesses a plugin can be mounted on. Rows
start as NULL and are filled in from the installed files at startup.
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("extensions") as batch:
        batch.add_column(sa.Column("components", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("extensions") as batch:
        batch.drop_column("components")
