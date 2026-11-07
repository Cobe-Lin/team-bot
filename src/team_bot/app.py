"""FastAPI application factory."""

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from team_bot import __version__
from team_bot.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Creates the HTTP application.

    Args:
        settings: Optional settings override, mainly for tests.

    Returns:
        The configured FastAPI app.
    """
    settings = settings or get_settings()
    app = FastAPI(title="team-bot", version=__version__)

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
