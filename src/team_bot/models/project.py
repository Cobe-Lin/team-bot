"""Projects and the local repositories attached to them."""

from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Project(Base):
    """A project: a directory on the server plus the repos bots work in.

    Attributes:
        owner_id: Creator, who manages repos and project-scoped settings.
        name: Display name; any text, unique per owner.
        path: Absolute project root, by default ``~/.team-bot/projects/<dir>``
            where the directory name is chosen separately from ``name``.
        danger_config: Project-level danger rule overrides, see ``danger.py``.
    """

    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("owner_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(500), default="")
    path: Mapped[str] = mapped_column(String(1024))
    danger_config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Repo(Base):
    """A local git repository attached to a project.

    Attributes:
        path: Absolute path on the server.
        url: Remote it was cloned from, when added by address.
        status: ``ready``, or ``cloning`` / ``failed`` while a clone runs or
            after it failed (``error`` says why).
    """

    __tablename__ = "repos"
    __table_args__ = (UniqueConstraint("project_id", "path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(String(1024))
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ready", server_default="ready")
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
