"""Command line interface: ``team-bot``."""

import os

import typer
import uvicorn
from sqlalchemy import select

from team_bot import __version__, migrate
from team_bot.auth import service
from team_bot.config import get_settings
from team_bot.db import make_engine, make_session_factory
from team_bot.models import User
from team_bot.tailscale import TailscaleError, start_serve
from team_bot.tunnel import TunnelError, start_tunnel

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
def verify_user(email: str = typer.Argument(..., help="Email of the account to verify.")) -> None:
    """Marks an account's email as verified (useful without SMTP)."""
    settings = get_settings()
    factory = make_session_factory(make_engine(settings.resolved_database_url))
    with factory() as session:
        user = session.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            typer.secho(f"No account for {email}", fg="red", err=True)
            raise typer.Exit(1)
        service.mark_verified(session, user)
    typer.echo(f"Verified {user.email}")


@app.command()
def start(
    host: str | None = typer.Option(None, help="Interface to bind; defaults to settings."),
    port: int | None = typer.Option(None, help="Port to listen on; defaults to settings."),
    reload: bool = typer.Option(False, help="Auto-reload on code changes (development)."),
    tunnel: bool = typer.Option(
        False, help="Expose the server on a public https URL via a Cloudflare quick tunnel."
    ),
    tailscale: bool = typer.Option(
        False,
        help="Serve on this machine's fixed https://….ts.net address, reachable only from "
        "your own Tailscale devices (e.g. your phone). Not needed for cloud deployments.",
    ),
) -> None:
    """Migrates the database and starts the server."""
    settings = get_settings()
    migrate_db()
    host = host or settings.host
    port = port or settings.port
    if (host, port) != (settings.host, settings.port):
        # Bot helper processes reach the server through settings.internal_url,
        # so the CLI overrides must land in settings, not only in uvicorn.
        os.environ["TEAM_BOT_HOST"] = host
        os.environ["TEAM_BOT_PORT"] = str(port)
        get_settings.cache_clear()
        settings = get_settings()
    if not (settings.web_dist / "index.html").is_file():
        typer.secho("Frontend not built; run `pnpm -C web build` to serve the UI.", fg="yellow")
    if tunnel and tailscale:
        typer.secho("Use either --tunnel or --tailscale, not both.", fg="red", err=True)
        raise typer.Exit(2)
    proc = None
    if tailscale:
        try:
            proc, url = start_serve(
                port, lambda msg, ok: typer.secho(msg, fg="green" if ok else "yellow")
            )
        except TailscaleError as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(1) from exc
        if not settings.public_url:
            os.environ["TEAM_BOT_PUBLIC_URL"] = url
            get_settings.cache_clear()
    if tunnel:
        try:
            proc, url = start_tunnel(port)
        except TunnelError as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(1) from exc
        if not settings.public_url:
            # Emailed links and secure cookies should use the tunnel address.
            os.environ["TEAM_BOT_PUBLIC_URL"] = url
            get_settings.cache_clear()
        typer.secho(f"Public URL: {url}", fg="green")
    typer.echo(f"team-bot {__version__} listening on http://{host}:{port}")
    try:
        uvicorn.run("team_bot.app:create_app", factory=True, host=host, port=port, reload=reload)
    finally:
        if proc is not None:
            proc.terminate()


if __name__ == "__main__":
    app()
