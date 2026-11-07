"""Preset system bots seeded at startup from ``team_bot/presets/bots``."""

from importlib import resources

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Bot
from team_bot.specs.presets import parse_preset


def seed_system_bots(session: Session) -> None:
    """Creates or refreshes the preset system bots, keyed by ``system_kind``.

    Each ``<kind>.md`` file holds a ``name:`` header and the persona body.
    """
    existing = {
        b.system_kind: b for b in session.scalars(select(Bot).where(Bot.system_kind.is_not(None)))
    }
    for entry in resources.files("team_bot.presets").joinpath("bots").iterdir():
        if not entry.name.endswith(".md"):
            continue
        kind = entry.name.removesuffix(".md")
        meta, body = parse_preset(entry.read_text(encoding="utf-8"))
        bot = existing.get(kind) or Bot(system_kind=kind, owner_id=None)
        bot.name = meta["name"]
        bot.description = body
        bot.visibility = "public"
        bot.allow_reference = True
        session.add(bot)
    session.commit()
