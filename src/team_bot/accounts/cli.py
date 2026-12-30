"""Runs the harness CLIs for account login and health checks.

Claude and Codex are checked with their print modes. CodeBuddy and ZCode
are checked through their ACP driver, the way bots run them, with every tool
call refused.
"""

import asyncio
import contextlib
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from team_bot.accounts.service import ANTIGRAVITY_TOKEN_FILES, antigravity_env
from team_bot.harness.base import HarnessDriver, TurnControl, TurnDone, TurnError, TurnRequest

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
DEVICE_URL = re.compile(r"https://\S+/device\S*")
DEVICE_CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")
ANY_URL = re.compile(r"https://\S+")
LOGIN_TIMEOUT = 15 * 60
"""Codex device codes expire after 15 minutes; ZCode logins get as long."""

NOT_LOGGED_IN = (
    "authentication required",
    "please use /login",
    "not logged in",
    "not signed in",
    "host executable was not found",
)
"""Output CLIs print (even with exit code 0) when auth or companion binaries are broken."""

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


async def _deny(_request) -> bool:
    return False


async def acp_check(driver: HarnessDriver, env: dict[str, str]) -> tuple[bool, str]:
    """Runs one turn through an ACP driver in an empty directory, tools refused."""
    with tempfile.TemporaryDirectory(prefix="team-bot-account-") as cwd:
        req = TurnRequest(prompt=CHECK_PROMPT, cwd=cwd, env=env)
        control = TurnControl()
        try:
            async with asyncio.timeout(CHECK_TIMEOUT):
                async for event in driver.run(req, _deny, control):
                    if isinstance(event, TurnDone):
                        return True, ANSI.sub("", event.text).strip()
                    if isinstance(event, TurnError):
                        return False, ANSI.sub("", event.message).strip()
        except TimeoutError:
            control.interrupt()
            return False, f"超过 {CHECK_TIMEOUT} 秒没有响应"
    return False, "没有收到回复"


async def check(
    harness: str,
    env: dict[str, str],
    secrets: list[str],
    driver: HarnessDriver | None = None,
) -> tuple[bool, str]:
    """Sends a one-line prompt through the CLI with the account's env.

    Args:
        harness: Harness name.
        env: The account's environment.
        secrets: Values to mask in the returned output.
        driver: The harness's ACP driver, for CodeBuddy and ZCode.

    Returns:
        Whether the CLI answered, and a short excerpt of its output.
    """
    if harness in ("claude", "codex"):
        exe = binary(harness)
        if exe is None:
            return False, f"服务器上没有安装 {harness}"
        if harness == "claude":
            argv = [exe, "-p", CHECK_PROMPT, "--max-turns", "1", "--setting-sources", ""]
        else:
            argv = [exe, "exec", "--skip-git-repo-check", CHECK_PROMPT]
        code, out = await _run(argv, env)
    elif driver is None:
        return False, f"服务器上没有可用的 {harness}"
    else:
        ok, out = await acp_check(driver, env)
        code = 0 if ok else 1
    out = _scrub(out, secrets)
    if code == 0 and not any(s in out.lower() for s in NOT_LOGGED_IN):
        return True, out[-200:] or "OK"
    return False, out[-500:] or f"退出码 {code}"


@dataclass
class LoginJob:
    """A CLI login run for one account.

    Codex logins are device logins (a page plus a one-time code); ZCode
    logins are an OAuth page whose callback the CLI polls for.

    Attributes:
        status: ``running``, ``done`` or ``failed``.
        url: Page to open (and, for Codex, enter the code on).
        code: One-time device code; ``None`` for ZCode.
        message: Last line of output, or the failure reason.
    """

    account_id: int
    status: str = "running"
    url: str | None = None
    code: str | None = None
    needs_input: bool = False
    message: str = ""
    submitted: list[str] = field(default_factory=list, repr=False)
    proc: asyncio.subprocess.Process | None = field(default=None, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)


@dataclass(frozen=True)
class LoginSpec:
    """How to run one harness's login.

    Attributes:
        argv: Command line.
        env: Extra environment (the account's CLI home).
        done_file: Primary file the CLI writes on success (its parent is cwd).
        needs_code: Whether the CLI must print a device code too.
        needs_input: Whether the user pastes an authorization code back to stdin.
        name: CLI name for messages.
        alt_done_files: Additional candidate files that also indicate success.
    """

    argv: list[str]
    env: dict[str, str]
    done_file: Path
    needs_code: bool
    name: str
    needs_input: bool = False
    alt_done_files: tuple[Path, ...] = ()


def codex_login(codex_home: Path) -> LoginSpec:
    """``codex login --device-auth`` into the account's ``CODEX_HOME``.

    Raises:
        RuntimeError: Codex is not installed.
    """
    exe = binary("codex")
    if exe is None:
        raise RuntimeError("服务器上没有安装 codex")
    return LoginSpec(
        argv=[exe, "login", "--device-auth"],
        env={"CODEX_HOME": str(codex_home)},
        done_file=codex_home / "auth.json",
        needs_code=True,
        name="codex",
    )


def antigravity_login(ag_home: Path) -> LoginSpec:
    """``agy login --no-browser`` into the account's isolated Antigravity home.

    Raises:
        RuntimeError: Antigravity CLI is not installed.
    """
    exe = binary("agy")
    if exe is None:
        raise RuntimeError("服务器上没有安装 agy，请先安装 Antigravity CLI")
    cli_dir = ag_home / ".gemini" / "antigravity-cli"
    token_files = tuple(cli_dir / name for name in ANTIGRAVITY_TOKEN_FILES)
    return LoginSpec(
        argv=[exe, "login", "--no-browser"],
        env=antigravity_env(ag_home),
        done_file=token_files[0],
        alt_done_files=token_files[1:],
        needs_code=False,
        needs_input=True,
        name="agy",
    )


def zcode_login(cli_path: str | None, zcode_home: Path, region: str) -> LoginSpec:
    """``zcode login <region> --no-browser`` into the account's data root.

    Args:
        cli_path: The ZCode CLI (``zcode`` or a ``.cjs`` file run with node).
        zcode_home: The account's ``ZCODE_HOME`` (ends in ``.zcode``).
        region: ``zai`` or ``bigmodel``.

    Raises:
        RuntimeError: ZCode is not installed.
    """
    if cli_path is None:
        raise RuntimeError("服务器上没有安装 ZCode CLI，请先在系统设置里安装 ZCode")
    if cli_path.endswith((".cjs", ".js")):
        node = binary("node")
        if node is None:
            raise RuntimeError("服务器上没有 node")
        argv = [node, cli_path]
    else:
        argv = [binary(cli_path) or cli_path]
    return LoginSpec(
        argv=[*argv, "login", region, "--no-browser"],
        env={"ZCODE_DATA_BASE_DIR": str(zcode_home.parent), "ZCODE_HOME": str(zcode_home)},
        done_file=zcode_home / "v2" / "credentials.json",
        needs_code=False,
        name="zcode",
    )


class Logins:
    """CLI logins in progress, one per account (in memory)."""

    def __init__(self) -> None:
        """Creates an empty registry."""
        self.jobs: dict[int, LoginJob] = {}

    def get(self, account_id: int) -> LoginJob | None:
        """The account's latest login job."""
        return self.jobs.get(account_id)

    async def start(self, account_id: int, spec: LoginSpec) -> LoginJob:
        """Starts a login and waits until its page (and code) is shown.

        Raises:
            RuntimeError: The CLI printed no login page.
        """
        await self.cancel(account_id)
        proc = await asyncio.create_subprocess_exec(
            *spec.argv,
            cwd=str(spec.done_file.parent),
            env={**os.environ, **spec.env, "NO_COLOR": "1"},
            stdin=asyncio.subprocess.PIPE if spec.needs_input else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        job = LoginJob(account_id=account_id, needs_input=spec.needs_input, proc=proc)
        self.jobs[account_id] = job
        shown = asyncio.Event()
        job.task = asyncio.create_task(self._follow(job, spec, shown))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(shown.wait(), 30)
        ready = job.url is not None and (job.code is not None or not spec.needs_code)
        if not ready and job.status == "running":
            await self.cancel(account_id)
            job.status, job.message = "failed", f"{spec.name} 没有给出登录地址"
        if not ready:
            raise RuntimeError(job.message or f"{spec.name} 没有给出登录地址")
        return job

    async def submit_code(self, account_id: int, code: str) -> LoginJob:
        """Feeds a pasted OAuth authorization code (or callback URL) to a waiting login.

        Raises:
            RuntimeError: No active code-input login is running for ``account_id``.
        """
        cleaned = code.strip()
        if not cleaned:
            raise RuntimeError("请先粘贴授权码或回调链接")
        job = self.jobs.get(account_id)
        if (
            job is None
            or job.status != "running"
            or not job.needs_input
            or job.proc is None
            or job.proc.stdin is None
            or job.proc.stdin.is_closing()
        ):
            raise RuntimeError("当前没有等待输入授权码的登录会话，请重新发起登录")
        job.submitted.append(cleaned)
        job.needs_input = False
        try:
            job.proc.stdin.write((cleaned + "\n").encode())
            await job.proc.stdin.drain()
            job.proc.stdin.close()
        except OSError as exc:
            raise RuntimeError("登录进程已结束，请重新发起登录") from exc
        if job.task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(job.task), 25)
            except TimeoutError:
                await self.cancel(account_id)
                job.status = "failed"
                job.message = (
                    "验证超时（25 秒无响应），请检查服务器网络或 HTTP/HTTPS 代理"
                    "是否能访问 oauth2.googleapis.com"
                )
        return job

    async def _follow(self, job: LoginJob, spec: LoginSpec, shown: asyncio.Event) -> None:
        proc = job.proc
        assert proc is not None and proc.stdout is not None
        url_re = DEVICE_URL if spec.needs_code else ANY_URL
        try:
            async with asyncio.timeout(LOGIN_TIMEOUT):
                async for raw in proc.stdout:
                    line = ANSI.sub("", raw.decode(errors="replace")).strip()
                    if not line:
                        continue
                    line = _scrub(line, job.submitted)
                    if job.url is None and (m := url_re.search(line)):
                        job.url = m.group(0).rstrip(".,)")
                    elif spec.needs_code and job.code is None and (m := DEVICE_CODE.search(line)):
                        job.code = m.group(0)
                    else:
                        job.message = line[:300]
                    if job.url and (job.code or not spec.needs_code):
                        shown.set()
                code = await proc.wait()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            job.status, job.message = "failed", "登录已过期，请重新发起登录"
            return
        finally:
            shown.set()
        done_files = (spec.done_file, *spec.alt_done_files)
        if code == 0 and any(p.is_file() and p.stat().st_size > 0 for p in done_files):
            job.status, job.message = "done", "登录成功"
        elif job.status == "running":
            job.status = "failed"
            job.message = _scrub(job.message, job.submitted) or f"{spec.name} 退出码 {code}"

    async def cancel(self, account_id: int) -> None:
        """Stops the account's running login, if any."""
        job = self.jobs.get(account_id)
        if job is None or job.status != "running":
            return
        job.status, job.message = "failed", "已取消"
        if job.proc and job.proc.stdin and not job.proc.stdin.is_closing():
            with contextlib.suppress(OSError):
                job.proc.stdin.close()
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
