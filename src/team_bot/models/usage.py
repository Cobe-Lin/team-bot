"""Persisted AI token usage records for team-wide admin analytics."""

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class TokenUsageRecord(Base):
    """Token consumption and cost accounting for one AI turn or background call.

    Records survive chat or bot deletions (nullable foreign keys with
    ``SET NULL``) so historical statistics stay consistent.

    Attributes:
        user_id: Team member attributed to the run; ``None`` when unattributable.
        bot_id: Bot that ran the turn, if any.
        chat_id: Chat the turn ran in, if any.
        project_id: Project associated with the chat, if any.
        message_id: Bot reply message id (unique when set) to avoid duplicates.
        source: Origin of the call (``dm``, ``group``, ``compact``,
            ``schedule``, ``meeting``, ``skill_job``, ``memory_extract``,
            ``schedule_parse``).
        harness: Driver name (e.g. ``claude``, ``codex``, ``zcode``).
        model: Resolved model identifier, empty if CLI default was unspecified.
        input_tokens: Billed input tokens (includes cached tokens when reported
            together by the driver).
        output_tokens: Generated output tokens.
        cache_read_tokens: Prompt-cache read tokens, when reported separately.
        cache_creation_tokens: Prompt-cache write tokens, when reported.
        context_tokens: Context window occupancy reported for the turn.
        context_window: Context window size reported for the turn.
        total_tokens: Effective total tokens for aggregation: exact
            ``input_tokens + output_tokens`` when available, otherwise
            ``context_tokens`` (with ``estimated=True``), else ``0``.
        estimated: True when ``total_tokens`` fell back to ``context_tokens``.
        cost_usd: Direct USD cost reported by the harness, if available.
        duration_ms: Wall-clock duration of the turn in milliseconds, if known.
        status: Final turn outcome (``done``, ``error``, ``interrupted``).
        created_at: UTC timestamp when the turn completed (or was backfilled).
    """

    __tablename__ = "token_usage_records"
    __table_args__ = (
        Index("ix_token_usage_created_user", "created_at", "user_id"),
        Index("ix_token_usage_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, default=None
    )
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), index=True, default=None
    )
    chat_id: Mapped[int | None] = mapped_column(
        ForeignKey("chats.id", ondelete="SET NULL"), index=True, default=None
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True, default=None
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), unique=True, default=None
    )
    source: Mapped[str] = mapped_column(String(24), default="dm", server_default="dm")
    harness: Mapped[str] = mapped_column(String(32), default="", server_default="", index=True)
    model: Mapped[str] = mapped_column(String(128), default="", server_default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_creation_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    context_tokens: Mapped[int | None] = mapped_column(Integer, default=None)
    context_window: Mapped[int | None] = mapped_column(Integer, default=None)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    cost_usd: Mapped[float | None] = mapped_column(Float, default=None)
    duration_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    status: Mapped[str] = mapped_column(String(16), default="done", server_default="done")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)
