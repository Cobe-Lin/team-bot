"""The web UI is built on start when missing or stale."""

import os

import pytest

from team_bot import webbuild


def _checkout(tmp_path):
    web = tmp_path / "web"
    (web / "src").mkdir(parents=True)
    (web / "package.json").write_text("{}")
    (web / "src" / "main.tsx").write_text("x")
    return web


def test_needs_build_tracks_sources(tmp_path):
    web = _checkout(tmp_path)
    dist = web / "dist"
    assert webbuild.needs_build(dist)
    dist.mkdir()
    (dist / "index.html").write_text("<html>")
    os.utime(web / "src" / "main.tsx", (1, 1))
    assert not webbuild.needs_build(dist)
    (web / "src" / "main.tsx").write_text("y")
    os.utime(dist / "index.html", (2, 2))
    assert webbuild.needs_build(dist)
    # A dist without sources next to it (an installed package) is never rebuilt.
    alone = tmp_path / "pkg" / "dist"
    alone.mkdir(parents=True)
    (alone / "index.html").write_text("<html>")
    assert not webbuild.needs_build(alone)


def test_build_installs_then_builds(tmp_path, monkeypatch):
    web = _checkout(tmp_path)
    calls = []

    def run(argv, cwd, env, check):
        calls.append(argv)
        assert cwd == web and env["COREPACK_ENABLE_DOWNLOAD_PROMPT"] == "0"
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(webbuild.shutil, "which", lambda n: "/x/npm" if n == "npm" else None)
    monkeypatch.setattr(webbuild.subprocess, "run", run)
    webbuild.build(web / "dist", lambda _: None)
    assert calls == [["npm", "install"], ["npm", "run", "build"]]

    calls.clear()
    (web / "node_modules").mkdir()
    monkeypatch.setattr(webbuild.shutil, "which", lambda n: "/x/" + n)
    webbuild.build(web / "dist", lambda _: None)
    assert calls == [["pnpm", "run", "build"]]


def test_build_reports_missing_node_and_failures(tmp_path, monkeypatch):
    web = _checkout(tmp_path)
    monkeypatch.setattr(webbuild.shutil, "which", lambda n: None)
    with pytest.raises(webbuild.BuildError, match="Node.js"):
        webbuild.build(web / "dist")
    monkeypatch.setattr(webbuild.shutil, "which", lambda n: "/x/" + n)
    monkeypatch.setattr(
        webbuild.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 2})()
    )
    with pytest.raises(webbuild.BuildError, match="退出码 2"):
        webbuild.build(web / "dist")
