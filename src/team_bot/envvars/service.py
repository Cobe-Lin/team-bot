"""Encrypting, masking and resolving environment variables."""

import re

from fastapi import Request

from team_bot.crypto import Cipher
from team_bot.models import EnvVar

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
