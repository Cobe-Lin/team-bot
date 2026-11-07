"""Specs: reusable markdown guidelines injected into bot system prompts."""

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Spec(Base):
    """A spec in the spec market.

    Attributes:
        owner_id: Author; ``None`` for built-in templates.
        category: Free-form category such as ``编程`` or ``需求文档``.
        content: Markdown body appended to the system prompt of bots using it.
        visibility: ``private`` or ``public`` (visible to every user).
        preset_key: Stable key of a built-in template, used for idempotent seeding.
        forked_from_id: Spec this one was copied from, if any.
    """

    __tablename__ = "specs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    title: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40), index=True)
    description: Mapped[str] = mapped_column(String(500), default="")
    content: Mapped[str] = mapped_column(Text)
    visibility: Mapped[str] = mapped_column(String(16), default="private")
    preset_key: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)
    forked_from_id: Mapped[int | None] = mapped_column(
        ForeignKey("specs.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)

    @property
    def is_preset(self) -> bool:
        """Whether this is a built-in template."""
        return self.preset_key is not None
