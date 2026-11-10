"""Preset system bots seeded at startup from ``team_bot/presets/bots``."""

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Bot, BotExtension, Extension
from team_bot.presets import load_presets

TOOL_KIND = "tool"
"""System bot whose runtime runs background work (schedule parsing, skill jobs)."""

BACKGROUND_KINDS = frozenset({TOOL_KIND})
"""System bots that never join chats; only admins see and edit them."""


PRESET_EXTENSIONS: dict[str, tuple[str, ...]] = {"skill_bot": ("skill-creator",)}
"""Bundled plugins (by preset key) mounted on a system bot when it is first created."""


def is_background(bot: Bot) -> bool:
    """Whether ``bot`` is a background system bot."""
    return bot.system_kind in BACKGROUND_KINDS


def persona_digest(text: str) -> str:
    """Digest of a persona, ignoring surrounding whitespace."""
    return hashlib.sha256(text.strip().encode()).hexdigest()


def apply_bot_preset(bot: Bot, meta: dict[str, str], body: str) -> None:
    """Overwrites ``bot``'s name and persona with the shipped preset."""
    bot.name = meta["name"]
    bot.description = body
    bot.preset_digest = persona_digest(body)


def seed_system_bots(session: Session, initial: dict[str, dict] | None = None) -> None:
    """Creates missing preset system bots and upgrades unedited ones.

    Each ``<kind>.md`` file holds a ``name:`` header and the persona body. An
    existing bot whose persona still matches the preset last applied to it
    follows the shipped file, so persona changes (such as renamed tools) reach
    old installs; admin-edited personas are kept. Chat system bots are public
    and referenceable; background ones are private.

    Args:
        session: Database session.
        initial: Per kind, field values (such as ``harness`` and ``model``)
            for a bot created now; empty values are skipped. Existing bots are
            never changed by this.
    """
    existing = {
        b.system_kind: b for b in session.scalars(select(Bot).where(Bot.system_kind.is_not(None)))
    }
    for kind, (meta, body) in load_presets("bots").items():
        bot = existing.get(kind)
        if bot is None:
            bot = Bot(system_kind=kind, owner_id=None)
            apply_bot_preset(bot, meta, body)
            for name, value in (initial or {}).get(kind, {}).items():
                if value:
                    setattr(bot, name, value)
            keys = PRESET_EXTENSIONS.get(kind, ())
            ids = [
                e.id
                for key in keys
                if (e := session.scalar(select(Extension).where(Extension.preset_key == key)))
            ]
            bot.extensions = [BotExtension(extension_id=i, position=n) for n, i in enumerate(ids)]
            session.add(bot)
        elif bot.preset_digest == persona_digest(bot.description) and bot.description != body:
            apply_bot_preset(bot, meta, body)
        background = kind in BACKGROUND_KINDS
        bot.visibility = "private" if background else "public"
        bot.allow_reference = not background
    session.commit()
