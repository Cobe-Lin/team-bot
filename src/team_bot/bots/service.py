"""Bot access rules, secrets and copying."""

import json

from sqlalchemy.orm import Session

from team_bot.crypto import Cipher
from team_bot.models import Bot, BotSpec, Spec, User
from team_bot.specs.routes import can_read_spec

_KEY_CONTEXT = "bot_api_key"
_SMTP_CONTEXT = "bot_smtp"


def can_view_bot(bot: Bot, user: User) -> bool:
    """Owners, plus everyone for public and system bots."""
    return bot.owner_id == user.id or bot.visibility == "public" or bot.system_kind is not None


def can_use_bot(bot: Bot, user: User) -> bool:
    """Whether ``user`` may add the bot to a chat without forking it."""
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


def set_specs(bot: Bot, spec_ids: list[int]) -> None:
    """Replaces the bot's mounted specs, keeping the given order."""
    bot.specs = [BotSpec(spec_id=sid, position=i) for i, sid in enumerate(dict.fromkeys(spec_ids))]


def copy_specs_for(session: Session, specs: list[Spec], user: User) -> list[int]:
    """Returns spec ids usable by ``user``, copying ones they cannot read."""
    ids = []
    for spec in specs:
        if can_read_spec(spec, user):
            ids.append(spec.id)
            continue
        copy = Spec(
            owner_id=user.id,
            title=spec.title,
            category=spec.category,
            description=spec.description,
            content=spec.content,
            forked_from_id=spec.id,
        )
        session.add(copy)
        session.flush()
        ids.append(copy.id)
    return ids


def fork_bot(session: Session, bot: Bot, user: User) -> Bot:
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
    specs = [session.get(Spec, sid) for sid in bot.spec_ids]
    set_specs(copy, copy_specs_for(session, [s for s in specs if s], user))
    return copy


def export_bot(session: Session, bot: Bot) -> dict:
    """Serializes a bot to portable JSON without secrets or env vars."""
    specs = [session.get(Spec, sid) for sid in bot.spec_ids]
    return {
        "team_bot_export": 1,
        "bot": {
            "name": bot.name,
            "description": bot.description,
            "harness": bot.harness,
            "model": bot.model,
            "effort": bot.effort,
            "danger_config": bot.danger_config or {},
        },
        "specs": [
            {
                "title": s.title,
                "category": s.category,
                "description": s.description,
                "content": s.content,
            }
            for s in specs
            if s
        ],
    }
