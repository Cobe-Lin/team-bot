"""bot preset digest

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-08 11:00:00

System bots created before this revision are assumed unedited, so their
current persona becomes the baseline and the next startup upgrades it to the
shipped preset.
"""

import hashlib

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("bots", schema=None) as batch_op:
        batch_op.add_column(sa.Column("preset_digest", sa.String(length=64), nullable=True))
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, description FROM bots WHERE system_kind IS NOT NULL")
    ).fetchall()
    for bot_id, description in rows:
        digest = hashlib.sha256((description or "").strip().encode()).hexdigest()
        conn.execute(
            sa.text("UPDATE bots SET preset_digest = :d WHERE id = :i"), {"d": digest, "i": bot_id}
        )


def downgrade() -> None:
    with op.batch_alter_table("bots", schema=None) as batch_op:
        batch_op.drop_column("preset_digest")
