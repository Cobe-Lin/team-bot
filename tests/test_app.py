from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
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
    assert "immutable" in resp.headers["cache-control"]
    assert client.get("/chats/1").headers["cache-control"] == "no-cache"


def test_large_responses_are_gzipped(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "app.js").write_text("console.log(1);" * 500)
    client = TestClient(create_app(Settings(home=tmp_path, web_dist=dist)))
    resp = client.get("/assets/app.js", headers={"Accept-Encoding": "gzip"})
    assert resp.headers["content-encoding"] == "gzip"


def test_migrations_upgrade_to_head(tmp_path):
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    migrate.upgrade(url)
    assert "alembic_version" in inspect(create_engine(url)).get_table_names()


def test_system_bots_inherit_the_instance_tool_runtime(tmp_path):
    """Upgrading keeps system bots on the harness and model they ran on before."""
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    migrate.upgrade(url, "0011")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO instance_settings (key, value, secret) VALUES"
                " ('tool_harness', :h, 0), ('tool_model', :m, 0)"
            ),
            {"h": b"codex", "m": b"gpt-x"},
        )
        conn.execute(
            text(
                "INSERT INTO bots (id, name, description, harness, visibility,"
                " allow_reference, system_kind, danger_config, avatar_version, created_at,"
                " updated_at) VALUES (:id, 'b', '', 'claude', 'public', 1, :kind, '{}', 0,"
                " '2026-01-01', '2026-01-01')"
            ),
            [{"id": 1, "kind": "bot_creator"}, {"id": 2, "kind": None}],
        )
    migrate.upgrade(url)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, harness, model FROM bots ORDER BY id")).fetchall()
    assert [tuple(r) for r in rows] == [(1, "codex", "gpt-x"), (2, "claude", None)]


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


def test_projects_live_under_the_data_dir_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("TEAM_BOT_PROJECTS_ROOT", raising=False)
    assert Settings(home=tmp_path, _env_file=None).projects_root == tmp_path / "projects"
    custom = Settings(home=tmp_path, projects_root=tmp_path / "elsewhere", _env_file=None)
    assert custom.projects_root == tmp_path / "elsewhere"
