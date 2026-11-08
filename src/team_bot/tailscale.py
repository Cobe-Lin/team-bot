"""Serves the local server to the user's own devices through Tailscale.

``tailscale serve`` gives the machine a fixed ``https://<host>.<tailnet>.ts.net``
address reachable only from devices logged in to the same tailnet, so a phone
can use the instance (PWA, push) without exposing it to the internet. Meant
for a server on a personal computer; a cloud deployment has its own address.
"""

import json
import re
import shutil
import socket
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

URL_RE = re.compile(r"https://[a-z0-9.-]+\.ts\.net")
ENABLE_RE = re.compile(r"https://login\.tailscale\.com/\S+")

MAC_APP_CLI = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
"""CLI bundled with the macOS app, which does not put ``tailscale`` on PATH."""

INSTALL_HINT = (
    "tailscale not found. Install it, log in, and install it on your phone too:\n"
    "  macOS:   brew install --cask tailscale-app   (or the App Store)\n"
    "  Linux:   curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up\n"
    "  Windows: winget install --id tailscale.tailscale"
)


FALLBACK_HTTPS_PORT = 8443
"""Used when another local program (e.g. a Kubernetes ingress) holds 443."""


def port_free(port: int) -> bool:
    """Returns whether ``port`` can be bound on all IPv4 interfaces.

    A process listening on ``*:443`` takes the tailnet address too, so
    connections would reach it instead of ``tailscale serve``.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


def https_port() -> int:
    """Returns 443, or :data:`FALLBACK_HTTPS_PORT` when 443 is taken locally."""
    return 443 if port_free(443) else FALLBACK_HTTPS_PORT


class TailscaleError(Exception):
    """Tailscale is missing, logged out, or refused to serve."""


def find_cli() -> str | None:
    """Returns the ``tailscale`` executable, including the macOS app's copy."""
    if exe := shutil.which("tailscale"):
        return exe
    return str(MAC_APP_CLI) if MAC_APP_CLI.is_file() else None


def machine_url(status: dict) -> str:
    """Returns this machine's ``https://…ts.net`` address from ``status --json``.

    Raises:
        TailscaleError: If Tailscale is not logged in and running.
    """
    if status.get("BackendState") != "Running":
        raise TailscaleError(
            f"Tailscale is not connected (state: {status.get('BackendState') or 'unknown'}); "
            "open the Tailscale app and log in."
        )
    name = (status.get("Self") or {}).get("DNSName", "").rstrip(".")
    if not name:
        raise TailscaleError(
            "Tailscale reported no MagicDNS name; enable MagicDNS for the tailnet."
        )
    return f"https://{name}"


def tailnet_url(exe: str) -> str:
    """Asks the running Tailscale for this machine's tailnet URL.

    Raises:
        TailscaleError: If the status cannot be read or Tailscale is offline.
    """
    try:
        out = subprocess.run(
            [exe, "status", "--json"], capture_output=True, text=True, timeout=15, check=False
        )
        status = json.loads(out.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        raise TailscaleError(f"could not read Tailscale status: {exc}") from exc
    return machine_url(status)


def start_serve(port: int, notify: Callable[[str, bool], None]) -> tuple[subprocess.Popen, str]:
    """Starts ``tailscale serve`` in the foreground, proxying HTTPS to ``port``.

    Returns at once so the server starts without waiting on Tailscale.
    Serves on 443 unless a local program already listens there.
    Stopping the process removes the serve configuration again. Progress is
    reported through ``notify(message, ok)``: the one-time link to enable
    HTTPS serving for the tailnet if needed, then success or failure.

    Returns:
        The process and the machine's tailnet URL.

    Raises:
        TailscaleError: If Tailscale is missing or not connected.
    """
    exe = find_cli()
    if exe is None:
        raise TailscaleError(INSTALL_HINT)
    url = tailnet_url(exe)
    public = https_port()
    if public != 443:
        url = f"{url}:{public}"
        notify(f"Port 443 is in use on this machine; serving on {public} instead.", False)
    proc = subprocess.Popen(
        [exe, "serve", f"--https={public}", f"http://127.0.0.1:{port}"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    def pump() -> None:
        ready = False
        tail: list[str] = []
        for line in proc.stdout:
            tail = [*tail[-19:], line.rstrip()]
            if ready:
                continue
            if link := ENABLE_RE.search(line):
                notify(
                    f"Enable Tailscale Serve for your tailnet (one time): {link.group(0)}", False
                )
            elif URL_RE.search(line):
                ready = True
                notify(f"Tailnet URL (your devices only): {url}", True)
        if not ready:
            detail = "\n".join(t for t in tail if t)
            notify(f"tailscale serve stopped:\n{detail}".rstrip(), False)

    threading.Thread(target=pump, daemon=True).start()
    return proc, url
