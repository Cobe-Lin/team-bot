"""Skills and plugins in the extension market, plus skill-creation jobs."""

from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Extension(Base):
    """A skill or Claude Code plugin; its files live in ``home/extensions/<id>``.

    Attributes:
        owner_id: Author; ``None`` for built-in presets.
        kind: ``skill`` (a folder with ``SKILL.md``) or ``plugin``
            (a folder with ``.claude-plugin/plugin.json``).
        name: Machine name from the SKILL.md frontmatter or plugin.json.
        title: Display title; defaults to ``name``.
        description: What it does and when to use it.
        category: Free-form category for the market.
        visibility: ``private`` or ``public``.
        source: ``upload``, ``github``, ``npm``, ``paste``, ``local``, ``created`` or ``preset``.
        source_url: GitHub URL, or ``local:<framework>/<kind>/<name>`` for local imports.
        preset_key: Stable key of a built-in preset, for idempotent seeding.
        forked_from_id: Extension this one was copied from.
        components: Counts of what the extension holds (see
            :func:`team_bot.extensions.compat.components`); ``None`` until scanned.
    """

    __tablename__ = "extensions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(1024), default="")
    category: Mapped[str] = mapped_column(String(40), index=True, default="其他")
    visibility: Mapped[str] = mapped_column(String(16), default="private")
    source: Mapped[str] = mapped_column(String(16), default="upload")
    source_url: Mapped[str | None] = mapped_column(String(500), default=None)
    preset_key: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)
    forked_from_id: Mapped[int | None] = mapped_column(
        ForeignKey("extensions.id", ondelete="SET NULL"), default=None
    )
    components: Mapped[dict | None] = mapped_column(JSON, default=None)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)

    @property
    def is_preset(self) -> bool:
        """Whether this is a built-in preset."""
        return self.preset_key is not None


class SkillJob(Base):
    """A background run of skill-creator that drafts a skill from a request.

    Attributes:
        prompt: The user's description of the skill they need.
        status: ``queued``, ``running``, ``done``, ``failed`` or ``accepted``.
        error: Failure reason.
        log: Progress lines (tool calls and agent text) for the UI.
        draft_dir: Skill folder relative to the job directory, once found.
        extension_id: Extension created when the draft was accepted.
    """

    __tablename__ = "skill_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    error: Mapped[str | None] = mapped_column(Text, default=None)
    log: Mapped[str] = mapped_column(Text, default="")
    draft_dir: Mapped[str | None] = mapped_column(String(255), default=None)
    extension_id: Mapped[int | None] = mapped_column(
        ForeignKey("extensions.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
