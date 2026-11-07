"""Password hashing, signing keys and JWTs."""

import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from team_bot.db import utcnow

TokenType = Literal["access", "refresh"]

_hasher = PasswordHasher()
_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    """Hashes a password with Argon2id.

    Args:
        password: Plain-text password.

    Returns:
        The encoded hash, including its parameters and salt.
    """
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Checks a password against a stored hash.

    Args:
        password_hash: Hash produced by ``hash_password``.
        password: Candidate plain-text password.

    Returns:
        True if the password matches.
    """
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# A valid hash to verify against when the user does not exist, so login timing
# does not reveal which emails are registered.
DUMMY_PASSWORD_HASH = _hasher.hash(secrets.token_hex(16))


def load_secret_key(configured: str | None, home: Path) -> str:
    """Returns the JWT signing key, creating a persistent one on first use.

    Args:
        configured: Key from settings; wins when set.
        home: Data directory holding ``secret.key``.

    Returns:
        The signing key.
    """
    if configured:
        return configured
    path = home / "secret.key"
    if path.is_file():
        return path.read_text().strip()
    home.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    return key


def hash_token(token: str) -> str:
    """Returns the SHA-256 hex digest of an opaque token."""
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class TokenClaims:
    """Verified claims of a JWT.

    Attributes:
        user_id: Subject user id.
        token_type: ``access`` or ``refresh``.
        version: User ``token_version`` at issue time.
    """

    user_id: int
    token_type: TokenType
    version: int


class TokenService:
    """Issues and verifies HS256 JWTs."""

    def __init__(self, secret_key: str, access_ttl: timedelta, refresh_ttl: timedelta) -> None:
        """Initializes the service.

        Args:
            secret_key: HMAC signing key.
            access_ttl: Lifetime of access tokens.
            refresh_ttl: Lifetime of refresh tokens.
        """
        self._key = secret_key
        self._ttl = {"access": access_ttl, "refresh": refresh_ttl}
        self.refresh_ttl = refresh_ttl

    def issue(self, user_id: int, token_type: TokenType, version: int) -> str:
        """Creates a signed token.

        Args:
            user_id: Subject user id.
            token_type: ``access`` or ``refresh``.
            version: The user's current ``token_version``.

        Returns:
            The encoded JWT.
        """
        now = utcnow()
        payload = {
            "sub": str(user_id),
            "typ": token_type,
            "ver": version,
            "iat": now,
            "exp": now + self._ttl[token_type],
            "jti": secrets.token_urlsafe(8),
        }
        return jwt.encode(payload, self._key, algorithm=_ALGORITHM)

    def verify(self, token: str, token_type: TokenType) -> TokenClaims | None:
        """Decodes and validates a token.

        Args:
            token: Encoded JWT.
            token_type: Expected token type.

        Returns:
            The claims, or ``None`` if the token is invalid, expired or of the
            wrong type.
        """
        try:
            payload = jwt.decode(
                token, self._key, algorithms=[_ALGORITHM], options={"require": ["exp", "sub"]}
            )
            claims = TokenClaims(int(payload["sub"]), payload["typ"], int(payload["ver"]))
        except (jwt.InvalidTokenError, KeyError, ValueError):
            return None
        return claims if claims.token_type == token_type else None
