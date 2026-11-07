"""Programmatic Alembic entry points used by the CLI and tests."""

from pathlib import Path

from alembic import command
from alembic.config import Config

_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def alembic_config(database_url: str) -> Config:
    """Builds an Alembic config pointing at the bundled migrations.

    Args:
        database_url: Database to migrate.

    Returns:
        An Alembic ``Config`` instance.
    """
    cfg = Config()
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def upgrade(database_url: str, revision: str = "head") -> None:
    """Upgrades the database schema.

    Args:
        database_url: Database to migrate.
        revision: Target revision, ``head`` by default.
    """
    command.upgrade(alembic_config(database_url), revision)
