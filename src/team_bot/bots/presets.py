"""Preset system bots seeded at startup from ``team_bot/presets/bots``."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Bot
from team_bot.specs.presets import load_presets


def apply_bot_preset(bot: Bot, meta: dict[str, str], body: str) -> None:
    """Overwrites ``bot``'s name and persona with the shipped preset."""
    bot.name = meta["name"]
    bot.description = body


def seed_system_bots(session: Session) -> None:
    """Creates missing preset system bots, keyed by ``system_kind``.

    Each ``<kind>.md`` file holds a ``name:`` header and the persona body.
    Existing bots keep their (possibly admin-edited) content but are always
    public and referenceable.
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
        bot.visibility = "public"
        bot.allow_reference = True
    session.commit()
