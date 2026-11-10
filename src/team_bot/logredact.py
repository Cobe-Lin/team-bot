"""Keeps credentials passed in URLs out of the server log.

Browsers cannot set headers on WebSockets, ``<img>``/download links or
emailed links, so those carry a token in the query string (``?token=``,
``?access=``). Uvicorn logs every request path in full, which would write
live login tokens and one-time email tokens to the console and log files.
"""

import logging
import re

SECRET_PARAMS = re.compile(r"([?&](?:token|access)=)[^&\s\"']+", re.IGNORECASE)
"""Query parameters whose values are credentials."""

LOGGERS = ("uvicorn.access", "uvicorn.error")
"""Uvicorn loggers that print request paths (access lines and WebSocket lines)."""


def redact(text: str) -> str:
    """Returns ``text`` with credential query values replaced by ``***``."""
    return SECRET_PARAMS.sub(r"\1***", text)


class RedactSecrets(logging.Filter):
    """Masks credential query values in a record's message and arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrites the record in place; never drops it."""
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {
                k: redact(v) if isinstance(v, str) else v for k, v in record.args.items()
            }
        return True


def install() -> None:
    """Adds the filter to uvicorn's loggers once; safe to call repeatedly."""
    for name in LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactSecrets) for f in logger.filters):
            logger.addFilter(RedactSecrets())
