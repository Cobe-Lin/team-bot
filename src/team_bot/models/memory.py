"""Long-term memories: project-scoped (groups) and per-user bot-scoped (DMs)."""

from datetime import datetime

from sqlalchemy import ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Memory(Base):
    """A persistent memory entry automatically injected into matching chats.

    Two scopes exist and are kept strictly separate:

    * ``project``: Shared by every group chat (and every bot in them) bound to
      ``project_id``. ``user_id`` and ``bot_id`` are ``None``.
    * ``bot``: Private to one human user's DMs with one bot (``user_id`` and
      ``bot_id`` set; ``project_id`` is ``None``). Survives new topics, engine
      switches, and deleting/reopening the DM.

    Attributes:
        scope: ``project`` or ``bot``.
        project_id: Target project for ``project`` scope.
        user_id: Owner user for ``bot`` scope.
        bot_id: Target bot for ``bot`` scope.
        category: Optional short category label (e.g. ``架构决策``, ``用户偏好``).
        title: Concise heading identifying the memory.
        content: Markdown body of the memory.
        source: How it was last written: ``manual``, ``bot`` (MCP tool), or
            ``auto`` (background extractor).
        created_by_user_id: Human who wrote it or triggered the bot turn.
        created_by_bot_id: Bot that saved it via MCP tool, if any.
        source_chat_id: Chat where the memory was recorded or extracted.
    """

    __tablename__ = "memories"
    __table_args__ = (
        Index("ix_memories_scope_project", "scope", "project_id"),
        Index("ix_memories_scope_user_bot", "scope", "user_id", "bot_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(16))
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True, default=None
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), index=True, default=None
    )
    category: Mapped[str] = mapped_column(String(32), default="", server_default="")
    title: Mapped[str] = mapped_column(String(120))
    content: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    created_by_bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), default=None
    )
    source_chat_id: Mapped[int | None] = mapped_column(
        ForeignKey("chats.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
