"""Command line interface: ``team-bot``."""

import asyncio
import os
import shutil
import subprocess
import sys

import typer
import uvicorn
from sqlalchemy import select

from team_bot import __version__, migrate, webbuild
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
    build: bool = typer.Option(
        True, help="Build the web UI first when it is missing or older than its sources."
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
    if build:
        try:
            webbuild.ensure_built(settings.web_dist, typer.echo)
        except webbuild.BuildError as exc:
            typer.secho(f"Web 界面构建失败：{exc}", fg="yellow", err=True)
    if not (settings.web_dist / "index.html").is_file():
        typer.secho(
            "Web 界面还没有构建，只有 API 可用；运行 `team-bot doctor` 查看原因。", fg="yellow"
        )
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
        uvicorn.run(
            "team_bot.app:create_app",
            factory=True,
            host=host,
            port=port,
            reload=reload,
            ws_ping_interval=25.0,
            ws_ping_timeout=45.0,
        )
    finally:
        if proc is not None:
            proc.terminate()


def _tool_version(argv: list[str]) -> str | None:
    if shutil.which(argv[0]) is None:
        return None
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "?"
    return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else "?"


def _check(ok: bool, label: str, detail: str, warn: bool = False) -> None:
    mark, color = ("OK  ", "green") if ok else (("WARN", "yellow") if warn else ("FAIL", "red"))
    typer.secho(f"[{mark}] {label}: {detail}", fg=color)


@app.command()
def doctor() -> None:
    """Checks what team-bot needs and how to install what is missing."""
    from team_bot.harness.install import RECIPES
    from team_bot.harness.registry import default_registry

    settings = get_settings()
    _check(sys.version_info >= (3, 12), "Python", sys.version.split()[0])
    node = _tool_version(["node", "--version"])
    _check(
        node is not None,
        "Node.js",
        node or "未安装；Web 界面构建和一键安装 Harness 都需要它：https://nodejs.org",
    )
    pm = webbuild.package_manager()
    _check(pm is not None, "包管理器", " ".join(pm) if pm else "没有 pnpm / npm")
    dist = settings.web_dist
    if not (dist / "index.html").is_file():
        _check(False, "Web 界面", "未构建；`team-bot start` 会自动构建", warn=True)
    elif webbuild.needs_build(dist):
        _check(False, "Web 界面", "源码有更新；下次 `team-bot start` 会重新构建", warn=True)
    else:
        _check(True, "Web 界面", str(dist))
    _check(True, "数据目录", str(settings.home))

    drivers = [d for d in default_registry()._drivers.values()]
    statuses = asyncio.run(_detect_all(drivers))
    available = 0
    typer.echo("\nHarness（Bot 背后的 Agent CLI，至少装一个）：")
    for driver, status in zip(drivers, statuses, strict=True):
        if status.available:
            available += 1
            _check(True, driver.label, status.version or "已安装")
        else:
            recipe = RECIPES.get(driver.name)
            how = f"安装：{recipe.command}，或在「系统设置」页一键安装" if recipe else "未安装"
            _check(False, driver.label, how, warn=True)
    if not available:
        typer.secho("\n还没有可用的 Harness，Bot 无法回复。先装一个，比如 Claude Code。", fg="red")
    typer.echo("\n启动：team-bot start    （手机访问：team-bot start --tailscale）")


async def _detect_all(drivers: list) -> list:
    return await asyncio.gather(*(d.detect() for d in drivers))


if __name__ == "__main__":
    app()
