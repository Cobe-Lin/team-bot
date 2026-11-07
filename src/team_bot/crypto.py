"""AES-256-GCM encryption for secrets stored in the database."""

import base64
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12


def load_master_key(configured: str | None, home: Path) -> bytes:
    """Returns the 256-bit master key, creating ``home/keyfile`` on first use.

    Args:
        configured: Base64 key from settings; wins when set.
        home: Data directory.

    Returns:
        The raw 32-byte key.

    Raises:
        ValueError: If the configured key is not 32 bytes of base64.
    """
    if configured:
        key = base64.urlsafe_b64decode(configured + "=" * (-len(configured) % 4))
    else:
        path = home / "keyfile"
        if path.is_file():
            key = base64.urlsafe_b64decode(path.read_text().strip())
        else:
            home.mkdir(parents=True, exist_ok=True)
            key = secrets.token_bytes(32)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(base64.urlsafe_b64encode(key).decode())
    if len(key) != 32:
        raise ValueError("encryption key must be 32 bytes")
    return key


class Cipher:
    """Encrypts short strings; output is ``nonce || ciphertext || tag``."""

    def __init__(self, key: bytes) -> None:
        """Initializes the cipher with a 32-byte key."""
        self._aead = AESGCM(key)

    def encrypt(self, plaintext: str, context: str = "") -> bytes:
        """Encrypts ``plaintext`` bound to ``context`` (associated data).

        Args:
            plaintext: Secret value.
            context: Label such as ``env_var`` that must match on decrypt, so a
                ciphertext cannot be replayed into another column.

        Returns:
            The encrypted blob.
        """
        nonce = secrets.token_bytes(_NONCE_BYTES)
        return nonce + self._aead.encrypt(nonce, plaintext.encode(), context.encode())

    def decrypt(self, blob: bytes, context: str = "") -> str:
        """Decrypts a blob produced by :meth:`encrypt`.

        Raises:
            cryptography.exceptions.InvalidTag: If the blob was tampered with or
                the key or context differ.
        """
        nonce, data = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
        return self._aead.decrypt(nonce, data, context.encode()).decode()
