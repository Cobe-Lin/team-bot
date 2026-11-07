"""Outgoing email: SMTP when configured, otherwise the server console."""

import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

from team_bot.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Mail:
    """An outgoing plain-text email.

    Attributes:
        sender_name: Optional display name for the From header.
    """

    to: str
    subject: str
    body: str
    sender_name: str | None = None


class Mailer(Protocol):
    """Sends emails."""

    def send(self, mail: Mail) -> None:
        """Sends one email; raises on delivery failure."""


class ConsoleMailer:
    """Prints emails to the server log instead of sending them.

    Used when no SMTP server is configured, so a self-hosted admin can still
    copy verification links from the terminal.
    """

    def send(self, mail: Mail) -> None:
        """Logs the email at WARNING so it shows with default log settings."""
        logger.warning(
            "SMTP not configured; email not sent.\n  From: %s\n  To: %s\n  Subject: %s\n\n%s",
            mail.sender_name or "team-bot",
            mail.to,
            mail.subject,
            mail.body,
        )


@dataclass
class SmtpMailer:
    """Sends emails through an SMTP server."""

    host: str
    port: int
    sender: str
    user: str | None = None
    password: str | None = field(default=None, repr=False)
    starttls: bool = True
    use_ssl: bool = False
    timeout: float = 15.0

    def send(self, mail: Mail) -> None:
        """Delivers the email.

        Raises:
            smtplib.SMTPException: If the server rejects the message.
            OSError: If the connection fails.
        """
        msg = EmailMessage()
        msg["From"] = (
            formataddr((mail.sender_name, self.sender)) if mail.sender_name else self.sender
        )
        msg["To"] = mail.to
        msg["Subject"] = mail.subject
        msg.set_content(mail.body)
        context = ssl.create_default_context()
        if self.use_ssl:
            client = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=context)
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        with client:
            if self.starttls and not self.use_ssl:
                client.starttls(context=context)
            if self.user:
                client.login(self.user, self.password or "")
            client.send_message(msg)


def mailer_from_settings(settings: Settings) -> Mailer:
    """Builds the instance mailer.

    Args:
        settings: Application settings.

    Returns:
        An ``SmtpMailer`` if ``smtp_host`` is set, else a ``ConsoleMailer``.
    """
    if not settings.smtp_host:
        return ConsoleMailer()
    return SmtpMailer(
        host=settings.smtp_host,
        port=settings.smtp_port,
        sender=settings.smtp_from or settings.smtp_user or f"team-bot@{settings.smtp_host}",
        user=settings.smtp_user,
        password=settings.smtp_password,
        starttls=settings.smtp_starttls,
        use_ssl=settings.smtp_ssl,
    )


def send_quietly(mailer: Mailer, mail: Mail) -> None:
    """Sends an email from a background task, logging instead of raising."""
    try:
        mailer.send(mail)
    except Exception:  # noqa: BLE001 - background task must not crash the worker
        logger.exception("Failed to send email to %s", mail.to)
