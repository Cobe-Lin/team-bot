"""account region

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-09 22:00:00

CodeBuddy edition or ZCode platform of a shared account.
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("harness_accounts") as batch:
        batch.add_column(sa.Column("region", sa.String(32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("harness_accounts") as batch:
        batch.drop_column("region")
