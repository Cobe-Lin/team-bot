import json
import re

import pytest
from fastapi.testclient import TestClient

from team_bot import migrate
from team_bot.app import create_app
from team_bot.config import Settings
from team_bot.extensions.store import ExtensionError
from team_bot.harness import fake as fake_module
from team_bot.mailer import Mail
from team_bot.tools.registry import ToolError, call_tool


class FakeMailer:
    def __init__(self):
        self.sent: list[Mail] = []

    def send(self, mail: Mail) -> None:
        self.sent.append(mail)

    def last_token(self) -> str:
        return re.search(r"token=([\w-]+)", self.sent[-1].body).group(1)


@pytest.fixture(autouse=True)
def _skill_link_home(tmp_path, monkeypatch):
    """Keeps global skill links out of the real home folder."""
    monkeypatch.setenv("TEAM_BOT_SKILL_LINK_HOME", str(tmp_path / "user-home"))


@pytest.fixture
def settings(tmp_path):
    s = Settings(
        home=tmp_path,
        projects_root=tmp_path / "projects",
        web_dist=tmp_path / "none",
        public_url="http://bot.test",
    )
    migrate.upgrade(s.resolved_database_url)
    return s


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def client(settings, mailer):
    with TestClient(create_app(settings, mailer=mailer)) as c:
        c.app.state.github_fetcher = _offline("github_fetch_failed")
        c.app.state.npm_fetcher = _offline("npm_fetch_failed")
        yield c


def _offline(code: str):
    """A fetcher that fails like a network error, so tests never download."""

    async def fetch(*args, **kwargs):
        raise ExtensionError(code)

    return fetch


def signup(client, mailer, email: str, name: str | None = None) -> dict[str, str]:
    """Registers (verifying if needed), logs in and returns auth headers."""
    resp = client.post(
        "/api/auth/register",
        json={"email": email, "password": "password1", "display_name": name or email.split("@")[0]},
    )
    assert resp.status_code == 201, resp.text
    if resp.json()["verification_required"]:
        client.post("/api/auth/verify", json={"token": mailer.last_token()})
    resp = client.post("/api/auth/login", json={"email": email, "password": "password1"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture
def alice(client, mailer):
    return signup(client, mailer, "alice@x.com", "Alice")


@pytest.fixture
def bob(client, mailer, alice):
    return signup(client, mailer, "bob@x.com", "Bob")


@pytest.fixture
def fake(client):
    """Installs a FakeDriver as the only harness."""
    from team_bot.harness.fake import FakeDriver
    from team_bot.harness.registry import HarnessRegistry

    driver = FakeDriver()
    client.app.state.harnesses = HarnessRegistry([driver])
    return driver


@pytest.fixture
def inproc_mcp(client, monkeypatch):
    """Routes the fake driver's ``!mcp`` calls straight to the tool registry."""

    async def call(req, arg):
        tool, _, raw = arg.partition(" ")
        token = req.mcp[0].env["TEAM_BOT_RUN_TOKEN"]
        run = client.app.state.runner.run_for_token(token)
        try:
            return f"[mcp {tool}: {await call_tool(client.app.state, run, tool, json.loads(raw or '{}'))}]"
        except ToolError as exc:
            return f"[mcp {tool} error: {exc}]"

    monkeypatch.setattr(fake_module, "_call_mcp", call)
