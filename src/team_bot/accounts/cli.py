"""Runs the harness CLIs for account login and health checks."""

import asyncio
import contextlib
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
DEVICE_URL = re.compile(r"https://\S+/device\S*")
DEVICE_CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")
LOGIN_TIMEOUT = 15 * 60
"""Codex device codes expire after 15 minutes."""

CHECK_TIMEOUT = 120
CHECK_PROMPT = "Reply with exactly: OK"


def binary(name: str) -> str | None:
    """Path of the ``name`` CLI on the server's PATH."""
    return shutil.which(name)


def _scrub(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


async def _run(
    argv: list[str], env: dict[str, str], stdin: str | None = None, timeout: float = CHECK_TIMEOUT
) -> tuple[int, str]:
    """Runs ``argv`` in an empty directory and returns ``(code, output)``."""
    with tempfile.TemporaryDirectory(prefix="team-bot-account-") as cwd:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env={**os.environ, **env},
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(
                proc.communicate(stdin.encode() if stdin is not None else None), timeout
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return -1, f"超过 {int(timeout)} 秒没有响应"
    return proc.returncode, ANSI.sub("", out.decode(errors="replace")).strip()


async def codex_api_key_login(codex_home: Path, key: str) -> tuple[bool, str]:
    """Logs the account's ``CODEX_HOME`` in with an API key (read from stdin)."""
    exe = binary("codex")
    if exe is None:
        return False, "服务器上没有安装 codex"
    code, out = await _run(
        [exe, "login", "--with-api-key"], {"CODEX_HOME": str(codex_home)}, stdin=key + "\n"
    )
    return code == 0, _scrub(out, [key])[-500:]


async def check(harness: str, env: dict[str, str], secrets: list[str]) -> tuple[bool, str]:
    """Sends a one-line prompt through the CLI with the account's env.

    Returns:
        Whether the CLI answered, and a short excerpt of its output.
    """
    exe = binary(harness)
    if exe is None:
        return False, f"服务器上没有安装 {harness}"
    if harness == "claude":
        argv = [exe, "-p", CHECK_PROMPT, "--max-turns", "1", "--setting-sources", ""]
    else:
        argv = [exe, "exec", "--skip-git-repo-check", CHECK_PROMPT]
    code, out = await _run(argv, env)
    out = _scrub(out, secrets)
    if code == 0:
        return True, out[-200:] or "OK"
    return False, out[-500:] or f"退出码 {code}"


@dataclass
class LoginJob:
    """A ``codex login --device-auth`` run for one account.

    Attributes:
        status: ``running``, ``done`` or ``failed``.
        url: Page to open and enter the code on.
        code: One-time device code.
        message: Last line of output, or the failure reason.
    """

    account_id: int
    status: str = "running"
    url: str | None = None
    code: str | None = None
    message: str = ""
    proc: asyncio.subprocess.Process | None = field(default=None, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)


class CodexLogins:
    """Device-code logins in progress, one per account (in memory)."""

    def __init__(self) -> None:
        """Creates an empty registry."""
        self.jobs: dict[int, LoginJob] = {}

    def get(self, account_id: int) -> LoginJob | None:
        """The account's latest login job."""
        return self.jobs.get(account_id)

    async def start(self, account_id: int, codex_home: Path) -> LoginJob:
        """Starts a device login and waits until the code is shown.

        Raises:
            RuntimeError: Codex is missing or printed no code.
        """
        await self.cancel(account_id)
        exe = binary("codex")
        if exe is None:
            raise RuntimeError("服务器上没有安装 codex")
        proc = await asyncio.create_subprocess_exec(
            exe,
            "login",
            "--device-auth",
            cwd=str(codex_home),
            env={**os.environ, "CODEX_HOME": str(codex_home), "NO_COLOR": "1"},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        job = LoginJob(account_id=account_id, proc=proc)
        self.jobs[account_id] = job
        shown = asyncio.Event()
        job.task = asyncio.create_task(self._follow(job, codex_home, shown))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(shown.wait(), 30)
        if job.code is None and job.status == "running":
            await self.cancel(account_id)
            job.status, job.message = "failed", "codex 没有给出登录码"
        if job.code is None:
            raise RuntimeError(job.message or "codex 没有给出登录码")
        return job

    async def _follow(self, job: LoginJob, codex_home: Path, shown: asyncio.Event) -> None:
        proc = job.proc
        assert proc is not None and proc.stdout is not None
        try:
            async with asyncio.timeout(LOGIN_TIMEOUT):
                async for raw in proc.stdout:
                    line = ANSI.sub("", raw.decode(errors="replace")).strip()
                    if not line:
                        continue
                    if job.url is None and (m := DEVICE_URL.search(line)):
                        job.url = m.group(0).rstrip(".,)")
                    elif job.code is None and (m := DEVICE_CODE.search(line)):
                        job.code = m.group(0)
                    else:
                        job.message = line[:300]
                    if job.url and job.code:
                        shown.set()
                code = await proc.wait()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            job.status, job.message = "failed", "登录码已过期，请重新发起登录"
            return
        finally:
            shown.set()
        if code == 0 and (codex_home / "auth.json").is_file():
            job.status, job.message = "done", "登录成功"
        elif job.status == "running":
            job.status = "failed"
            job.message = job.message or f"codex 退出码 {code}"

    async def cancel(self, account_id: int) -> None:
        """Stops the account's running login, if any."""
        job = self.jobs.get(account_id)
        if job is None or job.status != "running":
            return
        job.status, job.message = "failed", "已取消"
        if job.proc and job.proc.returncode is None:
            job.proc.kill()
        if job.task:
            job.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, ProcessLookupError):
                await job.task

    async def aclose(self) -> None:
        """Stops every running login."""
        for account_id in list(self.jobs):
            await self.cancel(account_id)
