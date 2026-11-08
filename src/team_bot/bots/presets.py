"""Preset system bots seeded at startup from ``team_bot/presets/bots``."""

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Bot
from team_bot.presets import load_presets


def persona_digest(text: str) -> str:
    """Digest of a persona, ignoring surrounding whitespace."""
    return hashlib.sha256(text.strip().encode()).hexdigest()


def apply_bot_preset(bot: Bot, meta: dict[str, str], body: str) -> None:
    """Overwrites ``bot``'s name and persona with the shipped preset."""
    bot.name = meta["name"]
    bot.description = body
    bot.preset_digest = persona_digest(body)


def seed_system_bots(session: Session) -> None:
    """Creates missing preset system bots and upgrades unedited ones.

    Each ``<kind>.md`` file holds a ``name:`` header and the persona body. An
    existing bot whose persona still matches the preset last applied to it
    follows the shipped file, so persona changes (such as renamed tools) reach
    old installs; admin-edited personas are kept. All are public and
    referenceable.
    """
    existing = {
        b.system_kind: b for b in session.scalars(select(Bot).where(Bot.system_kind.is_not(None)))
    }
    for kind, (meta, body) in load_presets("bots").items():
        bot = existing.get(kind)
        if bot is None:
            bot = Bot(system_kind=kind, owner_id=None)
            apply_bot_preset(bot, meta, body)
            session.add(bot)
        elif bot.preset_digest == persona_digest(bot.description) and bot.description != body:
            apply_bot_preset(bot, meta, body)
        bot.visibility = "public"
        bot.allow_reference = True
    session.commit()
