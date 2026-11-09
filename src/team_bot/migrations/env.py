"""Alembic environment; the URL comes from the programmatic config."""

from alembic import context

import team_bot.models  # noqa: F401  (registers tables)
from team_bot.db import Base, make_engine

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = config.get_main_option("sqlalchemy.url")
    engine = make_engine(url)
    is_sqlite = url.startswith("sqlite")
    with engine.connect() as connection:
        if is_sqlite:
            # Batch mode rebuilds a table by dropping and recreating it; with
            # foreign keys on, that drop fires ON DELETE CASCADE / SET NULL in
            # every referencing table (chat members, message senders, ...).
            # The pragma is ignored inside a transaction, so set it first.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=is_sqlite,
        )
        with context.begin_transaction():
            context.run_migrations()
        if is_sqlite:
            broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError(f"migration left dangling foreign keys: {broken[:5]}")
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
