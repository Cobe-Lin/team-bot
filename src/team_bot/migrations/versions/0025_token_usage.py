"""token usage records

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-29 17:20:00.000000

Adds ``token_usage_records`` for admin-only team AI token consumption
analytics and backfills historical bot replies that already stored usage
metadata in ``messages.meta``.
"""

import json
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def _parse_json(raw: object) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _nonneg_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def _nonneg_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and value >= 0:
        return float(value)
    return None


def _parse_dt(value: object) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _duration_ms(meta: dict) -> int | None:
    started = meta.get("started_at")
    finished = meta.get("finished_at")
    if not isinstance(started, str) or not isinstance(finished, str):
        return None
    try:
        start = datetime.fromisoformat(started.replace("Z", "+00:00"))
        end = datetime.fromisoformat(finished.replace("Z", "+00:00"))
    except ValueError:
        return None
    delta = int((end - start).total_seconds() * 1000)
    return delta if delta >= 0 else None


def _backfill_from_messages(conn: sa.Connection) -> None:
    """Seeds token usage records from historical bot replies."""
    chats = {
        row.id: (row.kind, row.project_id)
        for row in conn.execute(sa.text("SELECT id, kind, project_id FROM chats"))
    }
    if not chats:
        return

    bots = {
        row.id: (row.harness or "", row.model or "")
        for row in conn.execute(sa.text("SELECT id, harness, model FROM bots"))
    }
    dm_users: dict[int, int] = {}
    for row in conn.execute(
        sa.text("SELECT chat_id, user_id FROM chat_members WHERE user_id IS NOT NULL")
    ):
        kind, _ = chats.get(row.chat_id, ("", None))
        if kind == "dm" and row.chat_id not in dm_users:
            dm_users[row.chat_id] = row.user_id

    schedule_owners = {
        row.id: row.owner_id for row in conn.execute(sa.text("SELECT id, owner_id FROM schedules"))
    }
    meeting_owners = {
        row.id: row.owner_id for row in conn.execute(sa.text("SELECT id, owner_id FROM meetings"))
    }

    rows = conn.execute(
        sa.text(
            "SELECT id, chat_id, user_id, bot_id, kind, meta, status, created_at "
            "FROM messages ORDER BY chat_id ASC, id ASC"
        )
    ).fetchall()

    # Track the most recent trigger in each chat so group bot replies attribute
    # cleanly to the member (or schedule/meeting owner) that woke the bot.
    last_trigger: dict[int, tuple[int | None, str | None]] = {}
    records: list[dict] = []

    for row in rows:
        chat_id = row.chat_id
        meta = _parse_json(row.meta)
        if row.bot_id is None:
            if row.user_id is not None and row.kind == "text":
                last_trigger[chat_id] = (row.user_id, None)
            elif row.kind == "text":
                if (sid := meta.get("schedule_id")) is not None:
                    last_trigger[chat_id] = (schedule_owners.get(sid), "schedule")
                elif (mid := meta.get("meeting_id")) is not None:
                    last_trigger[chat_id] = (meeting_owners.get(mid), "meeting")
            continue

        if row.kind != "text" or row.status == "streaming":
            continue

        usage = meta.get("usage") if isinstance(meta.get("usage"), dict) else {}
        inp = _nonneg_int(usage.get("input_tokens")) or 0
        out = _nonneg_int(usage.get("output_tokens")) or 0
        cache_r = _nonneg_int(usage.get("cache_read_tokens")) or 0
        cache_c = _nonneg_int(usage.get("cache_creation_tokens")) or 0
        ctx = _nonneg_int(usage.get("context_tokens"))
        win = _nonneg_int(usage.get("context_window"))
        cost = _nonneg_float(usage.get("cost_usd"))

        if inp + out > 0:
            total = inp + out
            estimated = False
        elif ctx is not None and ctx > 0:
            total = ctx
            estimated = True
        else:
            total = 0
            estimated = False

        chat_kind, project_id = chats.get(chat_id, ("dm", None))
        trigger_user, trigger_source = last_trigger.get(chat_id, (None, None))
        if trigger_user is None and chat_kind == "dm":
            trigger_user = dm_users.get(chat_id)

        if meta.get("compact"):
            source = "compact"
        elif trigger_source:
            source = trigger_source
        else:
            source = "group" if chat_kind == "group" else "dm"

        harness, model = bots.get(row.bot_id, ("", ""))
        records.append(
            {
                "user_id": trigger_user,
                "bot_id": row.bot_id,
                "chat_id": chat_id,
                "project_id": project_id,
                "message_id": row.id,
                "source": source,
                "harness": harness,
                "model": model,
                "input_tokens": inp,
                "output_tokens": out,
                "cache_read_tokens": cache_r,
                "cache_creation_tokens": cache_c,
                "context_tokens": ctx,
                "context_window": win,
                "total_tokens": total,
                "estimated": estimated,
                "cost_usd": cost,
                "duration_ms": _duration_ms(meta),
                "status": row.status or "done",
                "created_at": _parse_dt(row.created_at),
            }
        )

    if records:
        table = sa.table(
            "token_usage_records",
            sa.column("user_id", sa.Integer),
            sa.column("bot_id", sa.Integer),
            sa.column("chat_id", sa.Integer),
            sa.column("project_id", sa.Integer),
            sa.column("message_id", sa.Integer),
            sa.column("source", sa.String),
            sa.column("harness", sa.String),
            sa.column("model", sa.String),
            sa.column("input_tokens", sa.Integer),
            sa.column("output_tokens", sa.Integer),
            sa.column("cache_read_tokens", sa.Integer),
            sa.column("cache_creation_tokens", sa.Integer),
            sa.column("context_tokens", sa.Integer),
            sa.column("context_window", sa.Integer),
            sa.column("total_tokens", sa.Integer),
            sa.column("estimated", sa.Boolean),
            sa.column("cost_usd", sa.Float),
            sa.column("duration_ms", sa.Integer),
            sa.column("status", sa.String),
            sa.column("created_at", sa.DateTime(timezone=True)),
        )
        conn.execute(sa.insert(table), records)


def upgrade() -> None:
    op.create_table(
        "token_usage_records",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("bot_id", sa.Integer(), nullable=True),
        sa.Column("chat_id", sa.Integer(), nullable=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("message_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=24), nullable=False, server_default="dm"),
        sa.Column("harness", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_creation_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("context_tokens", sa.Integer(), nullable=True),
        sa.Column("context_window", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="done"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_token_usage_records_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_token_usage_records_bot_id_bots"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
            name=op.f("fk_token_usage_records_chat_id_chats"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_token_usage_records_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_token_usage_records_message_id_messages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_token_usage_records")),
        sa.UniqueConstraint("message_id", name=op.f("uq_token_usage_records_message_id")),
    )
    with op.batch_alter_table("token_usage_records", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_token_usage_records_user_id"), ["user_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_token_usage_records_bot_id"), ["bot_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_token_usage_records_chat_id"), ["chat_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_token_usage_records_project_id"), ["project_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_token_usage_records_harness"), ["harness"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_token_usage_records_created_at"), ["created_at"], unique=False
        )
        batch_op.create_index(
            "ix_token_usage_created_user", ["created_at", "user_id"], unique=False
        )
        batch_op.create_index(
            "ix_token_usage_user_created", ["user_id", "created_at"], unique=False
        )

    _backfill_from_messages(op.get_bind())


def downgrade() -> None:
    with op.batch_alter_table("token_usage_records", schema=None) as batch_op:
        batch_op.drop_index("ix_token_usage_user_created")
        batch_op.drop_index("ix_token_usage_created_user")
        batch_op.drop_index(batch_op.f("ix_token_usage_records_created_at"))
        batch_op.drop_index(batch_op.f("ix_token_usage_records_harness"))
        batch_op.drop_index(batch_op.f("ix_token_usage_records_project_id"))
        batch_op.drop_index(batch_op.f("ix_token_usage_records_chat_id"))
        batch_op.drop_index(batch_op.f("ix_token_usage_records_bot_id"))
        batch_op.drop_index(batch_op.f("ix_token_usage_records_user_id"))

    op.drop_table("token_usage_records")
