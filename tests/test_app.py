from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from typer.testing import CliRunner

from team_bot import __version__, migrate
from team_bot.app import create_app
from team_bot.cli import app as cli_app
from team_bot.config import Settings, get_settings


def test_health(tmp_path):
    client = TestClient(create_app(Settings(home=tmp_path, web_dist=tmp_path / "none")))
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_spa_fallback_serves_index(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>app</html>")
    client = TestClient(create_app(Settings(home=tmp_path, web_dist=dist)))
    assert client.get("/chats/42").text == "<html>app</html>"
    assert client.get("/../../etc/passwd").text == "<html>app</html>"
    assert client.get("/api/nope").status_code == 404


def test_static_assets_served(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    client = TestClient(create_app(Settings(home=tmp_path, web_dist=dist)))
    resp = client.get("/assets/app.js")
    assert resp.status_code == 200
    assert resp.text == "console.log(1)"


def test_migrations_upgrade_to_head(tmp_path):
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    migrate.upgrade(url)
    assert "alembic_version" in inspect(create_engine(url)).get_table_names()


def test_cli_version():
    result = CliRunner().invoke(cli_app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_cli_verify_user(settings, client, monkeypatch):
    client.post(
        "/api/auth/register", json={"email": "a@x.com", "password": "12345678", "display_name": "A"}
    )
    client.post(
        "/api/auth/register", json={"email": "b@x.com", "password": "12345678", "display_name": "B"}
    )
    monkeypatch.setattr("team_bot.cli.get_settings", lambda: settings)
    result = CliRunner().invoke(cli_app, ["verify-user", "B@x.com"])
    assert result.exit_code == 0, result.output
    login = {"email": "b@x.com", "password": "12345678"}
    assert client.post("/api/auth/login", json=login).status_code == 200
    assert CliRunner().invoke(cli_app, ["verify-user", "ghost@x.com"]).exit_code == 1


def test_cli_start_port_reaches_internal_url(tmp_path, monkeypatch):
    """Bots reach the server via internal_url, so ``--port`` must change it too."""
    monkeypatch.setenv("TEAM_BOT_HOME", str(tmp_path))
    monkeypatch.delenv("TEAM_BOT_PORT", raising=False)
    monkeypatch.setattr("team_bot.cli.migrate_db", lambda: None)
    seen = {}
    monkeypatch.setattr(
        "team_bot.cli.uvicorn.run", lambda *a, **kw: seen.update(url=get_settings().internal_url)
    )
    get_settings.cache_clear()
    try:
        result = CliRunner().invoke(cli_app, ["start", "--port", "8766"])
    finally:
        get_settings.cache_clear()
    assert result.exit_code == 0, result.output
    assert seen["url"] == "http://127.0.0.1:8766"
