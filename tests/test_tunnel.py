"""Cloudflare quick tunnel helpers."""

import pytest

from team_bot import tunnel


def test_find_url():
    lines = [
        "INF Requesting new quick Tunnel on trycloudflare.com...",
        "INF |  https://brave-otter-12.trycloudflare.com                |",
    ]
    assert tunnel.find_url(lines) == "https://brave-otter-12.trycloudflare.com"
    assert tunnel.find_url(["nothing here"]) is None


def test_missing_cloudflared(monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda _: None)
    with pytest.raises(tunnel.TunnelError, match="brew install cloudflared"):
        tunnel.start_tunnel(8765)
