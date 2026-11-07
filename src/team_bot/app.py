"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from team_bot import __version__
from team_bot.auth.routes import admin_router
from team_bot.auth.routes import router as auth_router
from team_bot.auth.security import TokenService, load_secret_key
from team_bot.bots.avatar import generate_image
from team_bot.bots.routes import router as bots_router
from team_bot.config import Settings, get_settings
from team_bot.crypto import Cipher, load_master_key
from team_bot.db import make_engine, make_session_factory
from team_bot.envvars.routes import router as env_router
from team_bot.harness.registry import default_registry
from team_bot.harness.routes import router as harness_router
from team_bot.instance.settings import router as instance_router
from team_bot.mailer import Mailer, mailer_from_settings
from team_bot.specs.presets import seed_spec_presets
from team_bot.specs.routes import router as specs_router


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Seeds built-in data on startup."""
    with app.state.session_factory() as session:
        seed_spec_presets(session)
    yield


def create_app(settings: Settings | None = None, mailer: Mailer | None = None) -> FastAPI:
    """Creates the HTTP application.

    The database schema must already be migrated (``team-bot start`` does it).

    Args:
        settings: Optional settings override, mainly for tests.
        mailer: Optional mailer override; defaults to SMTP or console per settings.

    Returns:
        The configured FastAPI app.
    """
    settings = settings or get_settings()
    settings.home.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="team-bot", version=__version__, lifespan=_lifespan)
    app.state.settings = settings
    app.state.engine = make_engine(settings.resolved_database_url)
    app.state.session_factory = make_session_factory(app.state.engine)
    app.state.tokens = TokenService(
        load_secret_key(settings.secret_key, settings.home),
        access_ttl=timedelta(minutes=settings.access_token_minutes),
        refresh_ttl=timedelta(days=settings.refresh_token_days),
    )
    app.state.mailer = mailer or mailer_from_settings(settings)
    app.state.cipher = Cipher(load_master_key(settings.encryption_key, settings.home))
    app.state.harnesses = default_registry(fake=settings.fake_harness)
    app.state.image_generator = generate_image
    routers = (
        auth_router,
        admin_router,
        instance_router,
        specs_router,
        env_router,
        harness_router,
        bots_router,
    )
    for router in routers:
        app.include_router(router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        """Reports liveness and the running version."""
        return {"status": "ok", "version": __version__}

    _mount_frontend(app, settings)
    return app


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serves the built SPA, falling back to ``index.html`` for client routes."""
    dist = settings.web_dist
    index = dist / "index.html"
    if not index.is_file():
        return
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(candidate)
        return FileResponse(index)
