"""Encrypting, masking and resolving environment variables."""

import re

from fastapi import Request
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from team_bot.crypto import Cipher
from team_bot.models import Bot, ChatMember, EnvVar

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_SENSITIVE_HINTS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "PRIVATE", "SSH", "CREDENTIAL", "KEY")
_CONTEXT = "env_var"


def looks_sensitive(name: str) -> bool:
    """Guesses whether a variable name denotes a secret (passwords, keys, tokens)."""
    upper = name.upper()
    return any(hint in upper for hint in _SENSITIVE_HINTS)


def get_cipher(request: Request) -> Cipher:
    """Returns the app's cipher."""
    return request.app.state.cipher


def encrypt_value(cipher: Cipher, value: str) -> bytes:
    """Encrypts an env var value."""
    return cipher.encrypt(value, _CONTEXT)


def decrypt_value(cipher: Cipher, var: EnvVar) -> str:
    """Decrypts an env var value."""
    return cipher.decrypt(var.encrypted_value, _CONTEXT)


def mask(value: str, sensitive: bool) -> str:
    """Returns a display mask that never reveals more than the last 2 characters."""
    if sensitive or len(value) < 8:
        return "••••••"
    return "••••••" + value[-2:]


def clean_group(name: str) -> str:
    """Normalizes a group name: trimmed, inner whitespace collapsed."""
    return " ".join(name.split())


def bound_env_vars(
    session: Session, bot: Bot, member: ChatMember | None, project_id: int | None
) -> list[EnvVar]:
    """Every env var a bot receives in a chat, user scope first.

    Combines the bot's own bindings (single user-scope variables and whole
    user-scope groups of the bot owner) with the chat member's bindings
    (project-scope variables and groups of ``project_id``). Groups are read
    at call time, so variables added to a bound group are included.
    """
    ids = [*bot.env_var_ids, *((member.env_var_ids if member else None) or [])]
    clauses = []
    if ids:
        clauses.append(EnvVar.id.in_(ids))
    if bot.env_groups and bot.owner_id is not None:
        clauses.append(
            and_(
                EnvVar.owner_id == bot.owner_id,
                EnvVar.project_id.is_(None),
                EnvVar.group_name.in_(bot.env_groups),
            )
        )
    if member is not None and project_id is not None:
        for ref in member.env_groups or []:
            clauses.append(
                and_(
                    EnvVar.owner_id == ref.get("owner_id"),
                    EnvVar.project_id == project_id,
                    EnvVar.group_name == ref.get("name"),
                )
            )
    if not clauses:
        return []
    found = session.scalars(select(EnvVar).where(or_(*clauses))).all()
    return sorted(found, key=lambda v: (v.project_id is not None, v.group_name, v.name))
