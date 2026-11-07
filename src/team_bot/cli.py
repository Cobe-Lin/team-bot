"""Command line interface: ``team-bot``."""

import typer
import uvicorn

from team_bot import __version__, migrate
from team_bot.config import get_settings

app = typer.Typer(help="team-bot: human-like bots for your team.", no_args_is_help=True)


@app.command()
def version() -> None:
    """Prints the installed version."""
    typer.echo(__version__)


@app.command()
def migrate_db() -> None:
    """Applies pending database migrations."""
    settings = get_settings()
    settings.home.mkdir(parents=True, exist_ok=True)
    migrate.upgrade(settings.resolved_database_url)
    typer.echo(f"Database ready: {settings.resolved_database_url}")


@app.command()
def start(
    host: str | None = typer.Option(None, help="Interface to bind; defaults to settings."),
    port: int | None = typer.Option(None, help="Port to listen on; defaults to settings."),
    reload: bool = typer.Option(False, help="Auto-reload on code changes (development)."),
) -> None:
    """Migrates the database and starts the server."""
    settings = get_settings()
    migrate_db()
    host = host or settings.host
    port = port or settings.port
    if not (settings.web_dist / "index.html").is_file():
        typer.secho("Frontend not built; run `pnpm -C web build` to serve the UI.", fg="yellow")
    typer.echo(f"team-bot {__version__} listening on http://{host}:{port}")
    uvicorn.run("team_bot.app:create_app", factory=True, host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
