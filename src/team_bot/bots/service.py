"""Bot access rules, secrets and copying."""

import json
from pathlib import Path

from sqlalchemy.orm import Session

from team_bot.bots.presets import is_background
from team_bot.crypto import Cipher
from team_bot.extensions.service import mounted, usable_ids_for
from team_bot.models import Bot, BotExtension, User

_KEY_CONTEXT = "bot_api_key"
_SMTP_CONTEXT = "bot_smtp"


def can_view_bot(bot: Bot, user: User) -> bool:
    """Owners, plus everyone for public and system bots (admins for background ones)."""
    if is_background(bot):
        return user.is_admin
    return bot.owner_id == user.id or bot.visibility == "public" or bot.system_kind is not None


def can_use_bot(bot: Bot, user: User) -> bool:
    """Whether ``user`` may add the bot to a chat without forking it."""
    if is_background(bot):
        return False
    if bot.owner_id == user.id or bot.system_kind is not None:
        return True
    return bot.visibility == "public" and bot.allow_reference


def set_api_key(cipher: Cipher, bot: Bot, key: str | None) -> None:
    """Stores or clears the bot's API key override."""
    bot.encrypted_api_key = cipher.encrypt(key, _KEY_CONTEXT) if key else None


def get_api_key(cipher: Cipher, bot: Bot) -> str | None:
    """Returns the decrypted API key override, if any."""
    return cipher.decrypt(bot.encrypted_api_key, _KEY_CONTEXT) if bot.encrypted_api_key else None


def set_smtp(cipher: Cipher, bot: Bot, config: dict | None) -> None:
    """Stores or clears the bot's SMTP configuration."""
    bot.encrypted_smtp = cipher.encrypt(json.dumps(config), _SMTP_CONTEXT) if config else None


def get_smtp(cipher: Cipher, bot: Bot) -> dict | None:
    """Returns the decrypted SMTP configuration, if any."""
    if not bot.encrypted_smtp:
        return None
    return json.loads(cipher.decrypt(bot.encrypted_smtp, _SMTP_CONTEXT))


def set_extensions(bot: Bot, ids: list[int]) -> None:
    """Replaces the bot's mounted skills and plugins, keeping the given order."""
    bot.extensions = [
        BotExtension(extension_id=eid, position=i) for i, eid in enumerate(dict.fromkeys(ids))
    ]


def fork_bot(session: Session, home: Path, bot: Bot, user: User) -> Bot:
    """Copies ``bot`` for ``user``; secrets, env bindings and email are not copied."""
    copy = Bot(
        owner_id=user.id,
        name=bot.name,
        description=bot.description,
        harness=bot.harness,
        model=bot.model,
        effort=bot.effort,
        danger_config=dict(bot.danger_config or {}),
        forked_from_id=bot.id,
    )
    session.add(copy)
    session.flush()
    set_extensions(copy, usable_ids_for(session, home, bot.extension_ids, user))
    return copy


def export_bot(session: Session, bot: Bot) -> dict:
    """Serializes a bot to portable JSON without secrets or env vars.

    Mounted skills and plugins are listed by name only; files are not exported.
    """
    return {
        "team_bot_export": 2,
        "bot": {
            "name": bot.name,
            "description": bot.description,
            "harness": bot.harness,
            "model": bot.model,
            "effort": bot.effort,
            "danger_config": bot.danger_config or {},
        },
        "extensions": [{"kind": e.kind, "name": e.name} for e in mounted(session, bot)],
    }
