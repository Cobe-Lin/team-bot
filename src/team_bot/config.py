"""Runtime configuration loaded from environment variables and `.env`.

All settings use the ``TEAM_BOT_`` prefix, e.g. ``TEAM_BOT_DATABASE_URL``.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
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
        public_url: Externally reachable base URL, used in emailed links.
            Defaults to ``http://{host}:{port}``.
        secret_key: Key signing JWTs. Generated into ``home/secret.key`` if unset.
        access_token_minutes: Lifetime of access tokens.
        refresh_token_days: Lifetime of refresh tokens.
        smtp_host: SMTP server; when unset, emails are printed to the console.
        smtp_port: SMTP port.
        smtp_user: SMTP login, if the server requires authentication.
        smtp_password: SMTP password.
        smtp_from: Sender address for instance emails.
        smtp_starttls: Whether to upgrade the connection with STARTTLS.
        smtp_ssl: Whether to connect over implicit TLS (usually port 465).
        encryption_key: Base64 AES-256 master key for stored secrets. Generated
            into ``home/keyfile`` if unset.
        projects_root: Where quick-created projects live. Defaults to
            ``home/projects``, apart from the code so updates never touch it.
        image_api_base: OpenAI-compatible images API base URL for AI avatars.
        image_api_key: Key for the images API. Never commit it; use ``.env``
            or the admin settings page.
        image_model: Image model name.
        login_rate_limit: Failed logins allowed per email+IP per 15 minutes.
        max_turns: Bot turns allowed to run at once across the server; more
            wait their turn. ``0`` means no limit.
        fake_harness: Registers the scripted ``fake`` driver (tests, UI work).
    """

    model_config = SettingsConfigDict(env_prefix="TEAM_BOT_", env_file=".env", extra="ignore")

    home: Path = Field(default_factory=_default_home)
    database_url: str | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    web_dist: Path = Path(__file__).resolve().parents[2] / "web" / "dist"
    public_url: str | None = None
    secret_key: str | None = None
    access_token_minutes: int = 30
    refresh_token_days: int = 30
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    encryption_key: str | None = None
    projects_root: Path | None = None
    image_api_base: str | None = None
    image_api_key: str | None = None
    image_model: str | None = None
    login_rate_limit: int = 10
    max_turns: int = 8
    fake_harness: bool = False

    @model_validator(mode="after")
    def _default_projects_root(self) -> "Settings":
        if self.projects_root is None:
            self.projects_root = self.home / "projects"
        return self

    @property
    def resolved_database_url(self) -> str:
        """Returns the database URL, falling back to SQLite under ``home``."""
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.home / 'team-bot.db'}"

    @property
    def resolved_public_url(self) -> str:
        """Returns the public base URL without a trailing slash."""
        return (self.public_url or f"http://{self.host}:{self.port}").rstrip("/")

    @property
    def internal_url(self) -> str:
        """Returns the loopback URL bot helper processes use to reach the server."""
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"http://{host}:{self.port}"


@lru_cache
def get_settings() -> Settings:
    """Returns the process-wide settings instance."""
    return Settings()
