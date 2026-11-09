"""Encrypted environment variables."""

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class EnvVar(Base):
    """An environment variable owned by a user.

    Values are AES-GCM encrypted (see ``crypto.py``). Non-sensitive variables
    are injected into bot processes; sensitive ones are only readable through
    the approval-gated ``get_secret`` MCP tool.

    Attributes:
        project_id: ``None`` for user-global scope, else the project it belongs to.
        encrypted_value: ``nonce || ciphertext || tag``.
        sensitive: Whether the value is kept out of bot process environments.
        group_name: Optional group, e.g. one database's host, port and
            password; bots can bind the whole group. ``""`` for none.
    """

    __tablename__ = "env_vars"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True, default=None
    )
    name: Mapped[str] = mapped_column(String(128))
    encrypted_value: Mapped[bytes] = mapped_column(LargeBinary)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(String(500), default="")
    group_name: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)

    @property
    def scope(self) -> str:
        """``user`` or ``project``."""
        return "user" if self.project_id is None else "project"
