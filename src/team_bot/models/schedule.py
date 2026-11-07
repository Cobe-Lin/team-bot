"""Scheduled tasks that prompt a bot on a cron."""

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Schedule(Base):
    """A cron-triggered instruction delivered to a bot in a chat.

    Attributes:
        owner_id: User who created the task.
        bot_id: Bot that runs the instruction.
        chat_id: DM with the owner (global task) or a project group chat.
        project_id: Project of ``chat_id``, if any.
        description: The owner's original natural-language request.
        cron: Five-field crontab expression.
        timezone: IANA zone the cron is evaluated in.
        instruction: Prompt posted to the bot on each run.
        last_status: ``ok`` or an error message for the last run.
    """

    __tablename__ = "schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), default=None
    )
    description: Mapped[str] = mapped_column(String(2000), default="")
    cron: Mapped[str] = mapped_column(String(100))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    instruction: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    last_status: Mapped[str | None] = mapped_column(String(500), default=None)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
