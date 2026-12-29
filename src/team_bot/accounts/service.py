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

CodeBuddy accounts are API keys (``CODEBUDDY_API_KEY``); its subscription
login is tied to the server user's home directory, so subscriptions stay
with the server login.

ZCode accounts get their own data root (``ZCODE_HOME``) under
``<home>/accounts/<id>/zcode/.zcode``: a subscription is a ``zcode login``
there, a Coding Plan API key is written to the bridge's owner-only
``v2/acp-accounts.json`` and selected with ``ZCODE_PROVIDER``.

Antigravity accounts get their own isolated home under
``<home>/accounts/<id>/antigravity``: ``agy login --no-browser`` stores its
OAuth token under ``.gemini/antigravity-cli/`` (``antigravity-oauth-token-unified``
on ``agy`` 1.6.4+, or ``antigravity-oauth-token`` on older/SSH installs). Both
login and ``agy acp`` run with that ``HOME`` (plus ``--gemini-dir``),
``DBUS_SESSION_BUS_ADDRESS="disabled:"``, and blanked ``SSH_*`` variables so
multiple accounts stay strictly isolated on both Linux desktop and macOS.
"""

import contextlib
import json
import os
import secrets
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.crypto import Cipher
from team_bot.models import Bot, HarnessAccount

HARNESSES = ("claude", "codex", "antigravity", "codebuddy", "zcode")
KINDS = ("subscription", "api_key")
HARNESS_KINDS = {
    "claude": KINDS,
    "codex": KINDS,
    "antigravity": ("subscription",),
    "codebuddy": ("api_key",),
    "zcode": KINDS,
}
"""Account kinds each harness supports."""

ANTIGRAVITY_DIR_ENV = "TEAM_BOT_ANTIGRAVITY_DIR"
"""Internal env var carrying an Antigravity account's ``--gemini-dir`` path to ``AcpDriver``."""

ANTIGRAVITY_TOKEN_FILES = (
    "antigravity-oauth-token-unified",
    "antigravity-oauth-token",
)
"""OAuth token filenames written by ``agy login`` across CLI versions."""

REGIONS = {
    "codebuddy": ("", "internal", "ioa"),
    "zcode": ("zai", "bigmodel"),
}
"""Allowed ``region`` values: CodeBuddy edition, ZCode platform (first is default)."""

BASE_URL_HARNESSES = ("claude", "codebuddy")
"""Harnesses whose API key accounts may point at a custom endpoint."""

ZCODE_BASE_URLS = {
    "zai": "https://api.z.ai/api/anthropic",
    "bigmodel": "https://open.bigmodel.cn/api/anthropic",
}
"""Anthropic-compatible Coding Plan endpoints, used to check ZCode API keys."""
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


def zcode_home(home: Path, account_id: int) -> Path:
    """Creates (if needed) and returns the account's private ``ZCODE_HOME``.

    It ends in ``.zcode`` so the bridge passes it on to the CLI as
    ``ZCODE_DATA_BASE_DIR`` (its parent).
    """
    path = account_dir(home, account_id) / "zcode" / ".zcode"
    (path / "v2").mkdir(parents=True, exist_ok=True)
    for p in (account_dir(home, account_id), path.parent, path, path / "v2"):
        p.chmod(0o700)
    _credential_secret(path / "v2" / "credential-secret")
    return path


def _credential_secret(path: Path) -> None:
    """Gives the account's ZCode login its own encryption key file.

    ZCode CLI 0.17+ encrypts ``credentials.json`` with a key from the OS
    credential store. A service has none to unlock (macOS Keychain from a
    background process, Linux without Secret Service), so login fails with
    "System credential storage is unavailable". A ``credential-secret`` file
    (mode 600, 32-4096 bytes) next to ``credentials.json`` is the CLI's own
    fallback; it is never overwritten, since that would orphan the login.
    """
    if path.exists():
        return
    with contextlib.suppress(FileExistsError):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(48))


def zcode_logged_in(home: Path, account_id: int) -> bool:
    """Whether the account's ``ZCODE_HOME`` holds a ``zcode login``."""
    return (
        account_dir(home, account_id) / "zcode" / ".zcode" / "v2" / "credentials.json"
    ).is_file()


def write_zcode_key(home: Path, account_id: int, family: str, key: str) -> None:
    """Saves a Coding Plan API key where the ZCode bridge reads it.

    The bridge only accepts an owner-only regular file, so it is written to a
    temporary file with mode 600 and moved into place.

    Raises:
        ValueError: The key has characters the bridge rejects.
    """
    if not key or len(key) > 4096 or any(not ("!" <= c <= "~") for c in key):
        raise ValueError("API Key 只能包含可见的 ASCII 字符，且不能有空格")
    path = zcode_home(home, account_id) / "v2" / "acp-accounts.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"version": 1, "accounts": {family: {"apiKey": key}}}) + "\n")
    tmp.replace(path)


def antigravity_home(home: Path, account_id: int, server_home: Path | None = None) -> Path:
    """Creates (if needed) and returns the account's isolated Antigravity home.

    ``agy login --no-browser`` writes its OAuth token under
    ``<ag_home>/.gemini/antigravity-cli/`` (``antigravity-oauth-token-unified``
    or ``antigravity-oauth-token``), and ``agy acp`` runs with the same
    isolated ``HOME`` and ``--gemini-dir <ag_home>/.gemini``.

    The server user's ``.ssh`` directory and ``.gitconfig`` are linked in when
    present so ``git pull`` / ``git push`` inside Antigravity bot sessions can
    still use the server's Git credentials.
    """
    base = account_dir(home, account_id)
    ag_home = base / "antigravity"
    dirs = (
        base,
        ag_home,
        ag_home / ".gemini",
        ag_home / ".gemini" / "antigravity-cli",
        ag_home / ".config",
        ag_home / ".local",
        ag_home / ".local" / "share",
    )
    for p in dirs:
        p.mkdir(parents=True, exist_ok=True)
        p.chmod(0o700)
    real_home = server_home or Path.home()
    ssh_src = real_home / ".ssh"
    ssh_link = ag_home / ".ssh"
    if ssh_src.is_dir() and not (ssh_link.exists() or ssh_link.is_symlink()):
        ssh_link.symlink_to(ssh_src, target_is_directory=True)
    gitconfig_src = real_home / ".gitconfig"
    gitconfig_link = ag_home / ".gitconfig"
    if gitconfig_src.is_file() and not (gitconfig_link.exists() or gitconfig_link.is_symlink()):
        gitconfig_link.symlink_to(gitconfig_src)
    return ag_home


def antigravity_env(ag_home: Path) -> dict[str, str]:
    """Isolation env shared by ``agy login`` and ``agy acp``.

    ``agy`` 1.6.4+ checks ``$HOME/.gemini/antigravity-unified-session`` (always
    relative to ``HOME``, ignoring ``--gemini-dir``) and switches token filename
    when ``SSH_CONNECTION``/``SSH_CLIENT``/``SSH_TTY`` are non-empty. Using the
    same isolated ``HOME``, XDG directories, disabled D-Bus keyring, and blanked
    SSH variables for both login and runtime keeps multiple accounts strictly
    isolated whether the server runs under systemd, launchd, desktop, or SSH.
    """
    return {
        "HOME": str(ag_home),
        "XDG_CONFIG_HOME": str(ag_home / ".config"),
        "XDG_DATA_HOME": str(ag_home / ".local" / "share"),
        "DBUS_SESSION_BUS_ADDRESS": "disabled:",
        "GNOME_KEYRING_CONTROL": "",
        "SSH_CONNECTION": "",
        "SSH_CLIENT": "",
        "SSH_TTY": "",
    }


def antigravity_token_paths(home: Path, account_id: int) -> tuple[Path, ...]:
    """Candidate OAuth token files created by ``agy login`` for ``account_id``."""
    cli_dir = account_dir(home, account_id) / "antigravity" / ".gemini" / "antigravity-cli"
    return tuple(cli_dir / name for name in ANTIGRAVITY_TOKEN_FILES)


def antigravity_token_path(home: Path, account_id: int) -> Path:
    """Primary OAuth token file created by ``agy login`` for ``account_id``."""
    return antigravity_token_paths(home, account_id)[0]


def antigravity_logged_in(home: Path, account_id: int) -> bool:
    """Whether the account's isolated Antigravity directory holds an OAuth token."""
    return any(
        path.is_file() and path.stat().st_size > 0
        for path in antigravity_token_paths(home, account_id)
    )


def logged_in(home: Path, account: HarnessAccount, has_secret: bool) -> bool:
    """Whether the account has credentials the CLI can use."""
    if account.harness == "codex":
        return codex_logged_in(home, account.id)
    if account.harness == "antigravity":
        return antigravity_logged_in(home, account.id)
    if account.harness == "zcode" and account.kind == "subscription":
        return zcode_logged_in(home, account.id)
    return has_secret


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
    if account.harness == "antigravity":
        ag_home = antigravity_home(home, account.id)
        return {
            ANTIGRAVITY_DIR_ENV: str(ag_home / ".gemini"),
            **antigravity_env(ag_home),
        }
    if account.harness == "zcode":
        zhome = zcode_home(home, account.id)
        env = {"ZCODE_HOME": str(zhome), "ZCODE_DATA_BASE_DIR": str(zhome.parent)}
        if account.kind == "api_key":
            env["ZCODE_PROVIDER"] = f"builtin:{account.region or 'zai'}-coding-plan"
        if account.model:
            env["ZCODE_MODEL"] = account.model
        return env
    if account.harness == "codebuddy":
        return {
            "CODEBUDDY_API_KEY": get_secret(cipher, account) or "",
            "CODEBUDDY_AUTH_TOKEN": "",
            "CODEBUDDY_INTERNET_ENVIRONMENT": account.region or "",
            "CODEBUDDY_BASE_URL": account.base_url or "",
            **({"CODEBUDDY_MODEL": account.model} if account.model else {}),
        }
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


def catalog_env(session: Session, cipher: Cipher, home: Path, harness: str) -> dict[str, str]:
    """Environment for probing ``harness``'s model catalog via its shared account.

    Uses the harness's default account when logged in, falling back to any
    logged-in shared account for that harness, or ``{}`` (server login) when
    none is ready. Account-level model overrides are omitted so the CLI reports
    its own default.
    """
    rows = session.scalars(
        select(HarnessAccount)
        .where(HarnessAccount.harness == harness)
        .order_by(HarnessAccount.is_default.desc(), HarnessAccount.id)
    )
    for account in rows:
        if logged_in(home, account, bool(account.encrypted_secret)):
            env = account_env(cipher, home, account)
            env.pop("ZCODE_MODEL", None)
            return env
    return {}
