"""Runtime configuration loaded from environment variables and `.env`.

All settings use the ``TEAM_BOT_`` prefix, e.g. ``TEAM_BOT_DATABASE_URL``.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_home() -> Path:
    """Returns the default data directory, ``~/.team-bot``."""
    return Path.home() / ".team-bot"


class Settings(BaseSettings):
    """Application settings.

    Attributes:
        home: Directory holding local state (database, keyfile, uploads).
        database_url: SQLAlchemy URL. Defaults to a SQLite file under ``home``.
        host: Interface the HTTP server binds to.
        port: Port the HTTP server listens on.
        web_dist: Directory of the built frontend; served at ``/`` if present.
    """

    model_config = SettingsConfigDict(env_prefix="TEAM_BOT_", env_file=".env", extra="ignore")

    home: Path = Field(default_factory=_default_home)
    database_url: str | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    web_dist: Path = Path(__file__).resolve().parents[2] / "web" / "dist"

    @property
    def resolved_database_url(self) -> str:
        """Returns the database URL, falling back to SQLite under ``home``."""
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.home / 'team-bot.db'}"


@lru_cache
def get_settings() -> Settings:
    """Returns the process-wide settings instance."""
    return Settings()
