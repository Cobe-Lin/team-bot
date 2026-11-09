"""Credentials in request URLs never reach the server log."""

import logging

from team_bot import logredact


def _render(logger_name: str, msg: str, *args) -> str:
    logredact.install()
    logger = logging.getLogger(logger_name)
    record = logger.makeRecord(logger_name, logging.INFO, __file__, 1, msg, args, None)
    for f in logger.filters:
        f.filter(record)
    return record.getMessage()


def test_access_log_hides_tokens():
    """Access lines mask ``token`` and ``access`` values but keep the rest of the path."""
    line = _render(
        "uvicorn.access",
        '%s - "%s %s HTTP/%s" %d',
        "127.0.0.1:1",
        "GET",
        "/api/chats/3/attachments/9?token=eyJ.abc.def&download=1",
        "1.1",
        200,
    )
    assert "eyJ" not in line
    assert "/api/chats/3/attachments/9?token=***&download=1" in line


def test_websocket_and_share_lines_hide_tokens():
    """WebSocket lines and share attachment links are masked too."""
    ws = _render(
        "uvicorn.error", '%s - "WebSocket %s" [accepted]', "127.0.0.1:1", "/api/ws?token=secret1"
    )
    share = logredact.redact("/api/shares/abc/attachments/1?access=secret2")
    verify = logredact.redact("/verify-email?token=secret3")
    assert "secret" not in ws + share + verify
    assert share == "/api/shares/abc/attachments/1?access=***"


def test_install_is_idempotent():
    """Calling install for every app does not stack filters."""
    logredact.install()
    logredact.install()
    filters = logging.getLogger("uvicorn.access").filters
    assert sum(isinstance(f, logredact.RedactSecrets) for f in filters) == 1
