"""Shared harness accounts: secrets, per-account CLI homes and env mapping.

A bot runs under, in order: its own API key, its chosen account, the
harness's default account, or the server's own CLI login.

Claude accounts are pure environment: a subscription is a long-lived
``claude setup-token`` token (``CLAUDE_CODE_OAUTH_TOKEN``), an API key goes
to ``ANTHROPIC_API_KEY`` or, with a relay ``base_url``, to
``ANTHROPIC_AUTH_TOKEN``. Credentials the server process inherits (such as a
relay in its env file) are blanked so they cannot override the account.

Codex keeps its login in ``CODEX_HOME``, so each Codex account gets its own
directory under ``<home>/accounts/<id>/codex``.
"""

import json
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.crypto import Cipher
from team_bot.models import Bot, HarnessAccount

HARNESSES = ("claude", "codex")
KINDS = ("subscription", "api_key")
_CONTEXT = "harness_account"

_CLAUDE_VARS = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
)
"""Claude credentials an account replaces; unset ones are blanked."""

SERVER_CODEX_HOME = Path.home() / ".codex"
"""The server login's Codex home; its ``config.toml`` is shared with accounts."""


def set_secret(cipher: Cipher, account: HarnessAccount, secret: str | None) -> None:
    """Stores or clears the account's token or key."""
    account.encrypted_secret = cipher.encrypt(secret, _CONTEXT) if secret else None


def get_secret(cipher: Cipher, account: HarnessAccount) -> str | None:
    """Returns the decrypted token or key, if any."""
    if not account.encrypted_secret:
        return None
    return cipher.decrypt(account.encrypted_secret, _CONTEXT)


def account_dir(home: Path, account_id: int) -> Path:
    """Directory holding an account's CLI state."""
    return home / "accounts" / str(account_id)


def codex_home(home: Path, account_id: int, server_home: Path | None = None) -> Path:
    """Creates (if needed) and returns the account's private ``CODEX_HOME``.

    The server's ``config.toml`` is linked in so model and sandbox settings
    stay the same across accounts.
    """
    path = account_dir(home, account_id) / "codex"
    path.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.chmod(0o700)
    config = (server_home or SERVER_CODEX_HOME) / "config.toml"
    link = path / "config.toml"
    if config.is_file() and not (link.exists() or link.is_symlink()):
        link.symlink_to(config)
    return path


def codex_logged_in(home: Path, account_id: int) -> bool:
    """Whether the account's ``CODEX_HOME`` holds a login."""
    return (account_dir(home, account_id) / "codex" / "auth.json").is_file()


def write_codex_auth(home: Path, account_id: int, text: str) -> None:
    """Saves a pasted ``~/.codex/auth.json`` as the account's login.

    Raises:
        ValueError: ``text`` is not a JSON object.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("auth.json 不是有效的 JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("auth.json 应该是一个 JSON 对象")
    path = codex_home(home, account_id) / "auth.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o600)
    tmp.replace(path)


def remove_files(home: Path, account_id: int) -> None:
    """Deletes the account's CLI state directory."""
    shutil.rmtree(account_dir(home, account_id), ignore_errors=True)


def default_account(session: Session, harness: str) -> HarnessAccount | None:
    """The harness's default account, if one is set."""
    return session.scalar(
        select(HarnessAccount).where(
            HarnessAccount.harness == harness, HarnessAccount.is_default.is_(True)
        )
    )


def make_default(session: Session, account: HarnessAccount, on: bool) -> None:
    """Sets or clears ``account`` as its harness's only default."""
    if on:
        for other in session.scalars(
            select(HarnessAccount).where(
                HarnessAccount.harness == account.harness, HarnessAccount.id != account.id
            )
        ):
            other.is_default = False
    account.is_default = on


def account_for(session: Session, bot: Bot) -> HarnessAccount | None:
    """The account ``bot`` runs under: its own choice, else the default."""
    if bot.account_id:
        chosen = session.get(HarnessAccount, bot.account_id)
        if chosen is not None and chosen.harness == bot.harness:
            return chosen
    return default_account(session, bot.harness)


def account_env(cipher: Cipher, home: Path, account: HarnessAccount) -> dict[str, str]:
    """Environment variables that make the harness CLI use ``account``."""
    if account.harness == "codex":
        return {"CODEX_HOME": str(codex_home(home, account.id))}
    if account.harness != "claude":
        return {}
    env = dict.fromkeys(_CLAUDE_VARS, "")
    secret = get_secret(cipher, account) or ""
    if account.kind == "subscription":
        env["CLAUDE_CODE_OAUTH_TOKEN"] = secret
    elif account.base_url:
        env["ANTHROPIC_BASE_URL"] = account.base_url
        env["ANTHROPIC_AUTH_TOKEN"] = secret
    else:
        env["ANTHROPIC_API_KEY"] = secret
    if account.model:
        env["ANTHROPIC_MODEL"] = account.model
    return env


def default_env(session: Session, cipher: Cipher, home: Path, harness: str) -> dict[str, str]:
    """Env for runs outside a bot (tool harness jobs): the default account's."""
    account = default_account(session, harness)
    return account_env(cipher, home, account) if account else {}
