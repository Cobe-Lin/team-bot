"""Exposes the local server through a Cloudflare quick tunnel."""

import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterable

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

INSTALL_HINT = (
    "cloudflared not found. Install it first:\n"
    "  macOS:   brew install cloudflared\n"
    "  Linux:   https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/"
    "downloads/\n"
    "  Windows: winget install --id Cloudflare.cloudflared"
)


class TunnelError(Exception):
    """The tunnel could not be started."""


def find_url(lines: Iterable[str]) -> str | None:
    """Returns the first quick-tunnel URL printed by ``cloudflared``."""
    for line in lines:
        if match := URL_RE.search(line):
            return match.group(0)
    return None


def start_tunnel(port: int, timeout: float = 30.0) -> tuple[subprocess.Popen, str]:
    """Starts ``cloudflared tunnel --url`` to the local port.

    The process keeps running (and draining its output) until the caller
    terminates it.

    Returns:
        The process and its public ``https://*.trycloudflare.com`` URL.

    Raises:
        TunnelError: If cloudflared is missing or prints no URL in time.
    """
    exe = shutil.which("cloudflared")
    if exe is None:
        raise TunnelError(INSTALL_HINT)
    proc = subprocess.Popen(
        [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    found: list[str] = []
    ready = threading.Event()

    def pump() -> None:
        for line in proc.stdout:
            if not found and (url := find_url([line])):
                found.append(url)
                ready.set()

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.monotonic() + timeout
    while not ready.wait(0.2):
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.terminate()
            raise TunnelError("cloudflared did not report a tunnel URL")
    return proc, found[0]
