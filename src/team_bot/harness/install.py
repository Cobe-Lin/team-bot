"""One-click installation of harness CLIs from the web UI.

Each harness that can be installed has a fixed recipe: an argv list run
without a shell, never built from user input. Installs run as background
jobs on the server whose output is kept for the UI to show.
"""

import asyncio
import os
import shlex
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from team_bot.harness.registry import HarnessRegistry


@dataclass(frozen=True)
class Recipe:
    """How to install one harness CLI.

    Attributes:
        argv: Command run to install it.
        login: What the user still has to do once it is installed.
        unusable: Why the CLI can still be missing after a clean install,
            when that is not just the npm PATH (e.g. a desktop app it needs).
        then: Extra step run after the command succeeds, with the job (for
            log lines) and the registry; raises ``RuntimeError`` to fail.
        display: Human-readable command shown in the UI, when ``argv`` wraps
            a pipeline such as ``curl ... | bash``.
    """

    argv: tuple[str, ...]
    login: str
    unusable: str | None = None
    then: "Callable[[InstallJob, HarnessRegistry], Awaitable[None]] | None" = None
    display: str | None = None

    @property
    def command(self) -> str:
        """The command as it would be typed in a terminal."""
        return self.display or shlex.join(self.argv)


def _npm(package: str, login: str, unusable: str | None = None, then=None) -> Recipe:
    return Recipe(("npm", "install", "-g", package), login, unusable, then)


async def _zcode_cli(job: "InstallJob", registry: HarnessRegistry) -> None:
    """Fetches the ZCode CLI the bridge needs, then re-registers the driver.

    The bridge only wraps ``zcode.cjs``, which ships inside the desktop app.
    A Linux server has no desktop app, so the CLI is unpacked from the
    official package; on macOS the bridge uses ZCode.app.
    """
    from team_bot.harness import acp, zcode_cli

    if acp.find_zcode_cli() is None and sys.platform.startswith("linux"):
        job.add("没有找到 ZCode CLI，从 ZCode 官方 Linux 安装包中获取")
        await zcode_cli.install(job.add)
    # The driver captured where the CLI was at startup; look again.
    registry.replace(acp.zcode_driver())


RECIPES: dict[str, Recipe] = {
    "claude": _npm(
        "@anthropic-ai/claude-code",
        "在服务器终端运行一次 claude 按提示登录；或在 Bot 设置里填 Anthropic API Key。",
    ),
    "codex": _npm(
        "@openai/codex",
        "在服务器终端运行 codex login 登录；或在 Bot 设置里填 OpenAI API Key。",
    ),
    "gemini": _npm(
        "@google/gemini-cli",
        "在服务器终端运行一次 gemini 用 Google 账号登录；或在 Bot 设置里填 Gemini API Key。",
    ),
    "antigravity": Recipe(
        ("bash", "-c", "curl -fsSL https://antigravity.google/cli/install.sh | bash"),
        "在服务器终端运行一次 agy 用 Google 账号登录；或在 Bot 设置里填 Gemini API Key。",
        unusable=(
            "安装命令已完成，但 team-bot 仍找不到 agy，"
            "可能 ~/.local/bin 不在服务器的 PATH 中。把它加入 PATH 后重启 team-bot。"
        ),
        display="curl -fsSL https://antigravity.google/cli/install.sh | bash",
    ),
    "qwen": _npm("@qwen-code/qwen-code", "在服务器终端运行一次 qwen 按提示登录。"),
    "opencode": _npm("opencode-ai", "在服务器终端运行 opencode auth login 配置模型服务商。"),
    "kimi": _npm("@moonshot-ai/kimi-code", "在服务器终端运行一次 kimi 按提示登录。"),
    "deepseek": _npm(
        "@deepseek-ai/dsh",
        "在 Bot 设置里填 DeepSeek API Key；"
        "或在服务器上设置环境变量 DEEPSEEK_API_KEY 后重启 team-bot。",
    ),
    "codebuddy": _npm(
        "@tencent-ai/codebuddy-code",
        "在服务器终端运行一次 codebuddy，用 WorkBuddy 同一账号登录。",
    ),
    "zcode": _npm(
        "zcode-acp-server",
        "在服务器终端运行 zcode login 登录 ZCode 账号；macOS 上也可直接复用已登录的 ZCode 桌面端。",
        "zcode-acp-server 已装好，但没找到它要用的 ZCode CLI。macOS 请安装 ZCode 桌面端；"
        "Linux 上如果自动下载不成功，可把 zcode.cjs 的路径写进环境变量 ZCODE_BIN 后重启 team-bot。",
        then=_zcode_cli,
    ),
}
"""Install recipes by harness name. Harnesses missing here have none."""

LOG_LINES = 400
"""Output lines kept per job; older lines are dropped."""

TIMEOUT = 15 * 60
"""Seconds an install may run before it is stopped."""

NO_NODE = "服务器上没有找到 npm。请先安装 Node.js（https://nodejs.org，自带 npm），再点安装。"
EACCES = (
    "npm 没有权限写全局目录。可在服务器终端运行 "
    "npm config set prefix ~/.npm-global，并把 ~/.npm-global/bin 加入 PATH 后重启 team-bot；"
    "或用 nvm / Homebrew 安装的 Node.js。"
)


@dataclass
class InstallJob:
    """One install run and its output.

    Attributes:
        name: Harness being installed.
        command: The command line that runs.
        status: ``running``, ``succeeded`` or ``failed``.
        log: Output lines, oldest first.
        error: Why it failed, in words for the user.
        started_at: Wall-clock start time (epoch seconds).
        finished_at: Wall-clock end time, once finished.
    """

    name: str
    command: str
    status: str = "running"
    log: list[str] = field(default_factory=list)
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def add(self, line: str) -> None:
        """Appends an output line, keeping the last :data:`LOG_LINES`."""
        self.log.append(line[:1000])
        del self.log[:-LOG_LINES]

    def fail(self, error: str) -> None:
        """Marks the job failed with ``error``."""
        self.status, self.error, self.finished_at = "failed", error, time.time()

    def as_dict(self) -> dict:
        """JSON view for the API."""
        return {
            "name": self.name,
            "command": self.command,
            "status": self.status,
            "log": self.log,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class Installer:
    """Starts install jobs and remembers the latest one per harness.

    Args:
        recipes: Install recipes by harness name.
    """

    def __init__(self, recipes: dict[str, Recipe] | None = None):
        """Creates an installer with no jobs."""
        self.recipes = RECIPES if recipes is None else recipes
        self.jobs: dict[str, InstallJob] = {}
        self._tasks: set[asyncio.Task] = set()

    def start(self, name: str, registry: HarnessRegistry) -> InstallJob:
        """Starts installing ``name``, or returns the install already running.

        Args:
            name: Harness to install.
            registry: Re-probed once installed so the new CLI shows up.

        Raises:
            KeyError: ``name`` has no install recipe.
        """
        recipe = self.recipes[name]
        job = self.jobs.get(name)
        if job and job.status == "running":
            return job
        job = InstallJob(name, recipe.command)
        self.jobs[name] = job
        task = asyncio.create_task(self._run(job, recipe, registry))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: InstallJob, recipe: Recipe, registry: HarnessRegistry) -> None:
        exe = shutil.which(recipe.argv[0])
        if exe is None:
            job.fail(NO_NODE if recipe.argv[0] == "npm" else f"服务器上没有找到 {recipe.argv[0]}。")
            return
        env = os.environ | {"npm_config_fund": "false", "npm_config_update_notifier": "false"}
        job.add(f"$ {job.command}")
        try:
            proc = await asyncio.create_subprocess_exec(
                exe,
                *recipe.argv[1:],
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
        except OSError as exc:
            job.fail(f"启动安装命令失败：{exc}")
            return
        try:
            await asyncio.wait_for(self._pump(job, proc), TIMEOUT)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            job.fail(f"安装超过 {TIMEOUT // 60} 分钟仍未完成，已停止。请检查服务器网络后重试。")
            return
        except asyncio.CancelledError:
            proc.kill()
            raise
        if proc.returncode != 0:
            text = "\n".join(job.log)
            if "EACCES" in text or "permission denied" in text.lower():
                job.fail(EACCES)
            else:
                job.fail(f"安装命令退出码 {proc.returncode}，详见日志。")
            return
        if recipe.then is not None:
            try:
                await asyncio.wait_for(recipe.then(job, registry), TIMEOUT)
            except TimeoutError:
                job.fail(f"安装后续步骤超过 {TIMEOUT // 60} 分钟仍未完成，已停止。")
                return
            except RuntimeError as exc:
                job.fail(str(exc))
                return
        harnesses = await registry.describe(refresh=True)
        info = next((h for h in harnesses if h["name"] == job.name), None)
        if info and not info["available"]:
            job.fail(
                recipe.unusable
                or "安装命令已完成，但 team-bot 仍找不到这个 CLI，"
                "可能 npm 全局目录不在服务器的 PATH 中。把它加入 PATH 后重启 team-bot。"
            )
            return
        job.status, job.finished_at = "succeeded", time.time()

    @staticmethod
    async def _pump(job: InstallJob, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            if line:
                job.add(line)
        await proc.wait()

    async def aclose(self) -> None:
        """Stops running installs (on shutdown)."""
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
