"""Bots: configured agent personas that join chats."""

from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, LargeBinary, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from team_bot.db import Base, UtcDateTime, utcnow


class Bot(Base):
    """A bot in the bot market.

    Attributes:
        owner_id: Creator; ``None`` for system bots.
        description: Persona and duties; the core of the system prompt.
        harness: Driver name, e.g. ``claude`` or ``codex``.
        model: Model id from the driver catalog; ``None`` for the CLI default.
        effort: Reasoning effort; ``None`` for the CLI default.
        encrypted_api_key: Optional API key override injected into the CLI env.
        account_id: Shared harness account to run under; ``None`` follows the
            harness's default account.
        email: Bot's own sender address, if any.
        encrypted_smtp: Optional own SMTP config (encrypted JSON).
        visibility: ``private`` or ``public``.
        allow_reference: Whether others may add this bot to chats as-is.
        allow_edit: Whether other users may edit the persona, runtime and
            mounted skills of this public bot.
        forked_from_id: Bot this one was copied from.
        system_kind: Key of a preset system bot (``bot_creator``, ...).
        danger_config: ``{"disabled": [rule ids], "extra": [rules]}`` overrides.
        env_groups: Names of the owner's user-scope env var groups bound as a
            whole; variables later added to a group are included.
        preset_digest: Digest of the shipped persona last applied to a system
            bot; while the persona still matches it, startup upgrades it.
        avatar_file: Avatar filename under ``home/avatars``.
        avatar_version: Bumped on avatar changes for cache busting.
    """

    __tablename__ = "bots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    harness: Mapped[str] = mapped_column(String(32), default="claude")
    model: Mapped[str | None] = mapped_column(String(64), default=None)
    effort: Mapped[str | None] = mapped_column(String(32), default=None)
    encrypted_api_key: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("harness_accounts.id", ondelete="SET NULL"), default=None
    )
    email: Mapped[str | None] = mapped_column(String(254), default=None)
    encrypted_smtp: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    visibility: Mapped[str] = mapped_column(String(16), default="private")
    allow_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_edit: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    forked_from_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), default=None
    )
    system_kind: Mapped[str | None] = mapped_column(String(32), unique=True, default=None)
    danger_config: Mapped[dict] = mapped_column(JSON, default=dict)
    env_groups: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    preset_digest: Mapped[str | None] = mapped_column(String(64), default=None)
    avatar_file: Mapped[str | None] = mapped_column(String(128), default=None)
    avatar_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)

    extensions: Mapped[list["BotExtension"]] = relationship(
        cascade="all, delete-orphan", order_by="BotExtension.position", lazy="selectin"
    )
    env_bindings: Mapped[list["BotEnvBinding"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def extension_ids(self) -> list[int]:
        """Mounted skill and plugin ids in order."""
        return [e.extension_id for e in self.extensions]

    @property
    def env_var_ids(self) -> list[int]:
        """Bound user-scope env var ids."""
        return [b.env_var_id for b in self.env_bindings]


class BotExtension(Base):
    """A skill or plugin mounted on a bot."""

    __tablename__ = "bot_extensions"

    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), primary_key=True)
    extension_id: Mapped[int] = mapped_column(
        ForeignKey("extensions.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)


class BotEnvBinding(Base):
    """A user-scope env var bound to a bot (applies in every chat)."""

    __tablename__ = "bot_env_bindings"

    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), primary_key=True)
    env_var_id: Mapped[int] = mapped_column(
        ForeignKey("env_vars.id", ondelete="CASCADE"), primary_key=True
    )
