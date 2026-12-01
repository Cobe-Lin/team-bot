"""FastAPI application factory."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from team_bot import __version__, logredact
from team_bot.accounts.cli import Logins
from team_bot.accounts.routes import router as accounts_router
from team_bot.accounts.service import catalog_env as account_catalog_env
from team_bot.auth.ratelimit import LoginLimiter
from team_bot.auth.routes import admin_router, users_router
from team_bot.auth.routes import router as auth_router
from team_bot.auth.security import TokenService, load_secret_key
from team_bot.bots.avatar import generate_image
from team_bot.bots.presets import TOOL_KIND, seed_system_bots
from team_bot.bots.routes import router as bots_router
from team_bot.chats.hub import Hub
from team_bot.chats.routes import router as chats_router
from team_bot.chats.routes import ws_router
from team_bot.chats.runner import ChatRunner, recover_interrupted
from team_bot.config import Settings, get_settings
from team_bot.crypto import Cipher, load_master_key
from team_bot.danger.broker import Broker
from team_bot.danger.routes import router as danger_router
from team_bot.db import make_engine, make_session_factory
from team_bot.drafts.routes import router as drafts_router
from team_bot.envvars.routes import router as env_router
from team_bot.extensions import links as skill_links
from team_bot.extensions import search as ext_search
from team_bot.extensions import store as ext_store
from team_bot.extensions.jobs import SkillJobRunner
from team_bot.extensions.jobs import router as skill_jobs_router
from team_bot.extensions.routes import router as extensions_router
from team_bot.extensions.service import seed_extension_presets
from team_bot.harness.install import Installer
from team_bot.harness.registry import default_registry
from team_bot.harness.routes import router as harness_router
from team_bot.instance.settings import get_setting
from team_bot.instance.settings import router as instance_router
from team_bot.mailer import Mailer, mailer_from_settings
from team_bot.meetings.routes import bot_router as bot_meetings_router
from team_bot.meetings.routes import router as meetings_router
from team_bot.meetings.service import MeetingScheduler
from team_bot.memories.extractor import MemoryExtractor
from team_bot.memories.routes import router as memories_router
from team_bot.projects.clone import Cloner
from team_bot.projects.routes import router as projects_router
from team_bot.push.routes import router as push_router
from team_bot.push.service import Pusher
from team_bot.schedules.routes import bot_router as bot_schedules_router
from team_bot.schedules.routes import router as schedules_router
from team_bot.schedules.service import Scheduler
from team_bot.shares.routes import router as shares_router
from team_bot.tools.registry import mcp_specs
from team_bot.usage.routes import router as usage_router


def _legacy_tool_bot(app: FastAPI, session) -> dict[str, dict]:
    """The old 工具 Bot settings, carried onto the 后台助手 when it is created."""
    state = app.state

    def get(name: str) -> str | None:
        return get_setting(session, state.cipher, state.settings, name)

    return {TOOL_KIND: {"harness": get("tool_harness"), "model": get("tool_model")}}


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Seeds built-in data and binds realtime services to the server loop."""
    with app.state.session_factory() as session:
        seed_extension_presets(session, app.state.settings.home)
        skill_links.sync(app.state.settings.home)
        seed_system_bots(session, _legacy_tool_bot(app, session))
        app.state.broker.cancel_stale(session)
        app.state.skill_jobs.recover(session)
        app.state.cloner.recover(session)
        recover_interrupted(session)
    loop = asyncio.get_running_loop()
    app.state.hub.bind(loop)
    app.state.runner.bind(loop)
    app.state.memory_extractor.bind(loop)
    app.state.cloner.bind(loop)
    app.state.scheduler.start()
    app.state.meeting_scheduler.start()
    yield
    app.state.meeting_scheduler.shutdown()
    app.state.scheduler.shutdown()
    await app.state.memory_extractor.shutdown()
    await app.state.skill_jobs.shutdown()
    await app.state.cloner.shutdown()
    await app.state.installer.aclose()
    await app.state.logins.aclose()
    await app.state.runner.shutdown()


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
    # Uvicorn configures its loggers before calling this factory, so the filter sticks.
    logredact.install()
    app = FastAPI(title="team-bot", version=__version__, lifespan=_lifespan)
    # Phones reach the instance over a tailnet or the internet, where the
    # bundle and message pages are the bulk of each load.
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.state.settings = settings
    app.state.engine = make_engine(settings.resolved_database_url)
    app.state.session_factory = make_session_factory(app.state.engine)
    app.state.tokens = TokenService(
        load_secret_key(settings.secret_key, settings.home),
        access_ttl=timedelta(minutes=settings.access_token_minutes),
        refresh_ttl=timedelta(days=settings.refresh_token_days),
    )
    app.state.login_limiter = LoginLimiter(settings.login_rate_limit)
    app.state.mailer = mailer or mailer_from_settings(settings)
    app.state.cipher = Cipher(load_master_key(settings.encryption_key, settings.home))

    def _catalog_env(harness: str) -> dict[str, str]:
        with app.state.session_factory() as session:
            return account_catalog_env(session, app.state.cipher, app.state.settings.home, harness)

    app.state.harnesses = default_registry(fake=settings.fake_harness, catalog_env=_catalog_env)
    app.state.installer = Installer()
    app.state.image_generator = generate_image
    app.state.hub = Hub()
    app.state.runner = ChatRunner(app.state)
    app.state.memory_extractor = MemoryExtractor(app.state)
    app.state.broker = Broker(app.state)
    app.state.scheduler = Scheduler(app.state)
    app.state.meeting_scheduler = MeetingScheduler(app.state)
    app.state.pusher = Pusher(app.state)
    app.state.skill_jobs = SkillJobRunner(app.state)
    app.state.logins = Logins()
    app.state.server_logins = {}
    app.state.cloner = Cloner(app.state)
    downloads = settings.home / "tmp" / "downloads"
    app.state.github_fetcher = partial(ext_store.fetch_github_tarball, cache_dir=downloads)
    app.state.npm_fetcher = partial(ext_store.fetch_npm_package, cache_dir=downloads)
    app.state.skill_searcher = ext_search.search_skills_sh
    app.state.hub.listeners.append(app.state.pusher.on_message)
    app.state.internal_url = settings.internal_url

    @app.middleware("http")
    async def _sync_bound_port(request, call_next):
        server = request.scope.get("server")
        if server and len(server) == 2:
            host, port = server[0], server[1]
            if host and host != "testserver" and isinstance(port, int) and port > 0:
                loopback = "127.0.0.1" if host in ("0.0.0.0", "::", "::1", "") else host
                app.state.internal_url = f"http://{loopback}:{port}"
        return await call_next(request)

    app.state.runner.approver_factory = app.state.broker.approver
    app.state.runner.mcp_factory = lambda run: mcp_specs(app.state, run)
    routers = (
        auth_router,
        accounts_router,
        admin_router,
        users_router,
        instance_router,
        extensions_router,
        skill_jobs_router,
        env_router,
        harness_router,
        bots_router,
        projects_router,
        chats_router,
        danger_router,
        schedules_router,
        bot_schedules_router,
        meetings_router,
        bot_meetings_router,
        memories_router,
        drafts_router,
        push_router,
        shares_router,
        usage_router,
        ws_router,
    )
    for router in routers:
        app.include_router(router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        """Reports liveness and the running version."""
        return {"status": "ok", "version": __version__}

    _mount_frontend(app, settings)
    return app


class _ImmutableFiles(StaticFiles):
    """Static files whose names carry a content hash, cached for a year.

    A rebuild changes the names, and ``index.html`` (never cached) points at
    the new ones, so a reload still picks up a new version at once.
    """

    def file_response(self, *args, **kwargs):  # noqa: D102
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


_NO_CACHE = {"Cache-Control": "no-cache"}
_DAY_CACHE = {"Cache-Control": "public, max-age=86400"}


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serves the built SPA, falling back to ``index.html`` for client routes."""
    dist = settings.web_dist
    index = dist / "index.html"
    if not index.is_file():
        return
    if (dist / "assets").is_dir():
        app.mount("/assets", _ImmutableFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            images = candidate.suffix in {".png", ".jpg", ".svg", ".webp"}
            return FileResponse(candidate, headers=_DAY_CACHE if images else _NO_CACHE)
        return FileResponse(index, headers=_NO_CACHE)
