"""system bot runtime

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-08 15:00:00

System bots used to run on the instance tool harness and model. Each bot now
keeps its own, so copy the instance values onto system bots that have no model
yet; this keeps their behaviour unchanged after the upgrade.
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def _setting(conn, key: str) -> str | None:
    row = conn.execute(
        sa.text("SELECT value FROM instance_settings WHERE key = :k"), {"k": key}
    ).fetchone()
    if row is None or row[0] is None:
        return None
    value = row[0]
    return (value.decode() if isinstance(value, bytes) else str(value)) or None


def upgrade() -> None:
    conn = op.get_bind()
    harness = _setting(conn, "tool_harness")
    model = _setting(conn, "tool_model")
    if harness:
        conn.execute(
            sa.text(
                "UPDATE bots SET harness = :h WHERE system_kind IS NOT NULL"
                " AND (model IS NULL OR model = '')"
            ),
            {"h": harness},
        )
    if model:
        conn.execute(
            sa.text(
                "UPDATE bots SET model = :m WHERE system_kind IS NOT NULL"
                " AND (model IS NULL OR model = '')"
            ),
            {"m": model},
        )


def downgrade() -> None:
    pass
