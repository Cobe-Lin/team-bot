"""Chats, members, messages and attachments."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Chat(Base):
    """A conversation: ``dm`` (one user and one bot) or ``group`` (bound to a project).

    Attributes:
        project_id: Required for groups; optional for DMs, where it sets the
            bot's working directory to the project root.
        memory_cursor: Newest message id already scanned by background memory
            extraction.
    """

    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(String(120), default="")
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True, default=None
    )
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    memory_cursor: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class ChatMember(Base):
    """A user or bot in a chat. Exactly one of ``user_id`` / ``bot_id`` is set.

    Attributes:
        added_by: Who added a bot member; for referenced bots the owner's
            credentials are used regardless.
        repo_ids: Repos a bot works in for this chat (groups only).
        env_var_ids: Project-scoped env vars bound to a bot in this chat.
        env_groups: Project-scoped env var groups bound as a whole, as
            ``{"owner_id": int, "name": str}``; a group is per owner.
        worktree: The bot works in its own git worktrees of ``repo_ids``
            instead of the shared checkouts.
        driver_session: Harness session id to resume on the next turn.
        driver_key: ``harness@toolset:cwd`` the session belongs to; a mismatch starts fresh.
        driver_prompt: Digest of the persona the session last received; a
            mismatch tells drivers that cannot update it in place to resend it.
        memory_digest: Digest of the memory entries the session last received;
            a mismatch lets ACP drivers receive updated memories in place.
        context_start: Messages up to this id belong to an earlier topic and
            are never handed to the bot again.
        last_seen_message_id: For bots, the newest message already given as
            context; for users, the newest message read.
        pending_ids: For bots, other bots' replies that were still being
            written when this bot's turn passed them; handed over once done.
    """

    __tablename__ = "chat_members"
    __table_args__ = (
        UniqueConstraint("chat_id", "user_id"),
        UniqueConstraint("chat_id", "bot_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), index=True, default=None
    )
    added_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    repo_ids: Mapped[list] = mapped_column(JSON, default=list)
    env_var_ids: Mapped[list] = mapped_column(JSON, default=list)
    env_groups: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    worktree: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    driver_session: Mapped[str | None] = mapped_column(String(255), default=None)
    driver_key: Mapped[str | None] = mapped_column(String(1100), default=None)
    driver_prompt: Mapped[str | None] = mapped_column(String(64), default=None)
    memory_digest: Mapped[str | None] = mapped_column(String(64), default=None)
    context_start: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_seen_message_id: Mapped[int] = mapped_column(Integer, default=0)
    pending_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Message(Base):
    """A chat message.

    Attributes:
        kind: ``text``, ``system`` or ``card`` (approval / draft cards).
        status: ``done``, ``streaming``, ``error`` or ``interrupted``.
        meta: Structured extras: ``mentions``, ``attachments``, ``quote``,
            ``tools``, ``error``, and card payloads.
    """

    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_chat_id_id", "chat_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), default=None
    )
    kind: Mapped[str] = mapped_column(String(16), default="text")
    content: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="done")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class Attachment(Base):
    """An uploaded file, stored under ``home/uploads/chat-<id>/``."""

    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    uploader_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), default=None
    )
    filename: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(1024))
    size: Mapped[int] = mapped_column(Integer)
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
