"""Shared harness accounts (subscriptions or API keys) the team maintains."""

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class HarnessAccount(Base):
    """A login or API key a harness CLI runs under.

    Any member may add and maintain accounts, so a bot can switch to a
    colleague's account when one runs out of quota. Bots pick one explicitly
    or follow the harness's default account; with neither, the CLI uses the
    server's own login.

    Attributes:
        harness: ``claude``, ``codex``, ``codebuddy`` or ``zcode``.
        kind: ``subscription`` (an OAuth token or CLI login) or ``api_key``.
        encrypted_secret: The token or key (AES-GCM); ``None`` for Codex and
            ZCode subscriptions, whose login lives in the account's directory.
        base_url: Relay endpoint for Claude or CodeBuddy API keys; ``None``
            for the official API.
        region: CodeBuddy edition (``""`` overseas, ``internal``, ``ioa``) or
            ZCode platform (``zai``, ``bigmodel``); ``None`` for the others.
        model: Model to pin (``ANTHROPIC_MODEL``, ``CODEBUDDY_MODEL``, ``ZCODE_MODEL``).
        is_default: Whether bots without an explicit account use it.
        status: Result of the last check: ``unknown``, ``ok`` or ``error``.
        status_detail: Short message from the last check.
    """

    __tablename__ = "harness_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    harness: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    encrypted_secret: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    base_url: Mapped[str | None] = mapped_column(String(255), default=None)
    region: Mapped[str | None] = mapped_column(String(32), default=None)
    model: Mapped[str | None] = mapped_column(String(64), default=None)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(16), default="unknown")
    status_detail: Mapped[str] = mapped_column(String(500), default="")
    checked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
