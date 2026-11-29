"""Meetings registered in chat so their minutes can be fetched afterwards."""

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Meeting(Base):
    """A meeting whose minutes a bot fetches once it has ended.

    Attributes:
        owner_id: User who asked the bot to track the meeting.
        bot_id: Bot that reads the minutes and reports action items.
        chat_id: Chat the link was posted in and the report goes to.
        project_id: Project of ``chat_id``, if any.
        platform: ``feishu``, ``zoom`` or ``google``.
        invite_url: The link the user pasted.
        meeting_no: Platform meeting number parsed from the link.
        note: What the user wants the bot to look for, if anything.
        meeting_id: Feishu meeting id once resolved from the number.
        topic: Meeting subject reported by the platform.
        status: ``pending``, ``done``, ``failed``, ``unsupported`` or ``cancelled``.
        minute_token: Feishu 妙记 token once the meeting has one.
        starts_at / ends_at: Expected start and end, shown on the calendar and
            used to schedule the first check.
        started_at / ended_at: Actual times reported by the platform.
        attempts: Number of poll cycles run so far.
        last_error: Why the last check did not deliver, if it did not.
        minutes_attachment_id: Attachment row holding the delivered minutes.
    """

    __tablename__ = "meetings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), default=None
    )
    platform: Mapped[str] = mapped_column(String(20))
    invite_url: Mapped[str] = mapped_column(String(500))
    meeting_no: Mapped[str] = mapped_column(String(64), default="", index=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    meeting_id: Mapped[str] = mapped_column(String(64), default="")
    topic: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    minute_token: Mapped[str] = mapped_column(String(64), default="")
    starts_at: Mapped[datetime] = mapped_column(UtcDateTime)
    ends_at: Mapped[datetime] = mapped_column(UtcDateTime)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(500), default="")
    minutes_attachment_id: Mapped[int | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL"), default=None
    )
    registered_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
