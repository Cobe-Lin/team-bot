"""Serving to the user's own devices over Tailscale, and the refresh cookie."""

import pytest
from fastapi.testclient import TestClient

from team_bot import tailscale
from team_bot.app import create_app


def test_machine_url_from_status():
    status = {"BackendState": "Running", "Self": {"DNSName": "mac.tail1234.ts.net."}}
    assert tailscale.machine_url(status) == "https://mac.tail1234.ts.net"
    with pytest.raises(tailscale.TailscaleError, match="not connected"):
        tailscale.machine_url({"BackendState": "NeedsLogin"})


def test_missing_tailscale(monkeypatch):
    monkeypatch.setattr(tailscale.shutil, "which", lambda _: None)
    monkeypatch.setattr(tailscale, "MAC_APP_CLI", tailscale.Path("/nonexistent/Tailscale"))
    with pytest.raises(tailscale.TailscaleError, match="tailscale-app"):
        tailscale.start_serve(8765, lambda *_: None)


def test_serve_output_patterns():
    assert tailscale.ENABLE_RE.search("  https://login.tailscale.com/f/serve?node=abc  ")
    assert tailscale.URL_RE.search("https://mac.tail1234.ts.net/")
    assert not tailscale.URL_RE.search("https://login.tailscale.com/f/serve")


@pytest.mark.parametrize(
    ("base_url", "headers", "secure"),
    [
        ("http://127.0.0.1:8766", {}, False),  # the computer itself, plain http
        ("http://127.0.0.1:8766", {"x-forwarded-proto": "https"}, True),  # via tailscale serve
        ("https://mac.tail1234.ts.net", {}, True),
        ("http://bot.example", {}, True),  # other hosts follow the https public URL
    ],
)
def test_refresh_cookie_secure_flag(settings, mailer, base_url, headers, secure):
    settings.public_url = "https://mac.tail1234.ts.net"
    with TestClient(create_app(settings, mailer=mailer), base_url=base_url) as c:
        c.post(
            "/api/auth/register",
            json={"email": "a@x.io", "password": "password1", "display_name": "A"},
        )
        resp = c.post(
            "/api/auth/login", json={"email": "a@x.io", "password": "password1"}, headers=headers
        )
    assert resp.status_code == 200, resp.text
    cookie = resp.headers["set-cookie"]
    assert ("Secure" in cookie) is secure


def test_https_port_falls_back_when_443_is_taken(monkeypatch):
    monkeypatch.setattr(tailscale, "port_free", lambda port: False)
    assert tailscale.https_port() == tailscale.FALLBACK_HTTPS_PORT
    monkeypatch.setattr(tailscale, "port_free", lambda port: True)
    assert tailscale.https_port() == 443
