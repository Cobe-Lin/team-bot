import logging

from team_bot.config import Settings
from team_bot.mailer import ConsoleMailer, Mail, SmtpMailer, mailer_from_settings, send_quietly


def test_console_mailer_when_smtp_unset(tmp_path, caplog):
    mailer = mailer_from_settings(Settings(home=tmp_path))
    assert isinstance(mailer, ConsoleMailer)
    with caplog.at_level(logging.WARNING):
        mailer.send(Mail("a@x.com", "Hi", "link: http://x/verify"))
    assert "http://x/verify" in caplog.text


def test_smtp_mailer_from_settings(tmp_path):
    mailer = mailer_from_settings(
        Settings(home=tmp_path, smtp_host="smtp.x.com", smtp_user="me@x.com", smtp_password="p")
    )
    assert isinstance(mailer, SmtpMailer)
    assert mailer.sender == "me@x.com"
    assert "password=" not in repr(mailer)


def test_send_quietly_swallows_errors(caplog):
    class Broken:
        def send(self, mail):
            raise OSError("down")

    send_quietly(Broken(), Mail("a@x.com", "s", "b"))
    assert "Failed to send email" in caplog.text
