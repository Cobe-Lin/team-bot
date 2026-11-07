import re

import pytest
from fastapi.testclient import TestClient

from team_bot import migrate
from team_bot.app import create_app
from team_bot.config import Settings
from team_bot.mailer import Mail


class FakeMailer:
    def __init__(self):
        self.sent: list[Mail] = []

    def send(self, mail: Mail) -> None:
        self.sent.append(mail)

    def last_token(self) -> str:
        return re.search(r"token=([\w-]+)", self.sent[-1].body).group(1)


@pytest.fixture
def settings(tmp_path):
    s = Settings(home=tmp_path, web_dist=tmp_path / "none", public_url="http://bot.test")
    migrate.upgrade(s.resolved_database_url)
    return s


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def client(settings, mailer):
    return TestClient(create_app(settings, mailer=mailer))
