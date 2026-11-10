"""Builds the web UI on ``team-bot start`` when it is missing or out of date.

Users who clone the repo should not need to remember a separate frontend
build step; the server builds it once with whatever Node package manager is
available and rebuilds only when the sources change.
"""

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

SOURCES = ("src", "public", "index.html", "package.json", "pnpm-lock.yaml", "vite.config.ts")
"""Paths under the web directory whose changes call for a rebuild."""

NODE_HINT = (
    "没有找到 Node.js。请安装 Node.js 20+（https://nodejs.org），或运行 scripts/install.sh。"
)


class BuildError(Exception):
    """The web UI could not be built."""


def source_dir(dist: Path) -> Path | None:
    """Returns the frontend source directory for ``dist``, if this is a checkout."""
    web = dist.parent
    return web if (web / "package.json").is_file() else None


def _newest(web: Path) -> float:
    newest = 0.0
    for name in SOURCES:
        path = web / name
        if path.is_file():
            newest = max(newest, path.stat().st_mtime)
        elif path.is_dir():
            for child in path.rglob("*"):
                if child.is_file():
                    newest = max(newest, child.stat().st_mtime)
    return newest


def needs_build(dist: Path) -> bool:
    """Whether ``dist`` is missing or older than the frontend sources."""
    index = dist / "index.html"
    if not index.is_file():
        return True
    web = source_dir(dist)
    return web is not None and _newest(web) > index.stat().st_mtime


def package_manager() -> list[str] | None:
    """Returns the command prefix of the best available package manager.

    pnpm is preferred (the repo has a pnpm lockfile), then pnpm through
    corepack (bundled with Node), then npm.
    """
    if shutil.which("pnpm"):
        return ["pnpm"]
    if shutil.which("corepack"):
        return ["corepack", "pnpm"]
    if shutil.which("npm"):
        return ["npm"]
    return None


def build(dist: Path, echo: Callable[[str], None] = print) -> None:
    """Installs frontend dependencies if needed and builds ``dist``.

    Args:
        dist: Output directory of the build (``web/dist``).
        echo: Receives progress messages.

    Raises:
        BuildError: No checkout, no Node.js, or a command failed.
    """
    web = source_dir(dist)
    if web is None:
        raise BuildError(f"{dist} 不存在，且找不到前端源码目录。")
    pm = package_manager()
    if pm is None:
        raise BuildError(NODE_HINT)
    steps = []
    if not (web / "node_modules").is_dir():
        install = ["install", "--frozen-lockfile"] if pm[-1] == "pnpm" else ["install"]
        steps.append([*pm, *install])
    steps.append([*pm, "run", "build"])
    for argv in steps:
        echo(f"$ {' '.join(argv)}")
        env = os.environ | {"COREPACK_ENABLE_DOWNLOAD_PROMPT": "0"}
        try:
            result = subprocess.run(argv, cwd=web, env=env, check=False)
        except OSError as exc:
            raise BuildError(f"无法运行 {argv[0]}：{exc}") from exc
        if result.returncode != 0:
            raise BuildError(f"`{' '.join(argv)}` 失败（退出码 {result.returncode}）。")


def ensure_built(dist: Path, echo: Callable[[str], None] = print) -> None:
    """Builds ``dist`` when :func:`needs_build` says so."""
    if needs_build(dist):
        echo("正在构建 Web 界面（只在首次启动或前端代码更新后进行）…")
        build(dist, echo)
