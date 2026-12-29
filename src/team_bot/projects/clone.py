"""Clones repos added by remote address, in the background.

Only network transports are accepted (``https``, ``http``, ``ssh`` and the
scp-like ``git@host:path``), so an address can never reach a local path or
git's ``ext::`` command transport. Addresses with an embedded password or
token are refused: they would be stored in plain text; private repos use the
server's own git credentials (an SSH key or a credential helper) instead.
"""

import asyncio
import inspect
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Repo

CLONE_TIMEOUT = 15 * 60
"""Seconds a single clone may take."""

_SCP_RE = re.compile(r"^(?P<user>[A-Za-z0-9._-]+)@(?P<host>[A-Za-z0-9.-]+):(?P<path>[^\s:][^\s]*)$")
_SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9._~/%+-]+$")
_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_STAGE_RE = re.compile(
    r"^(?:remote:\s*)?(?P<stage>Enumerating objects|Counting objects|Compressing objects|"
    r"Receiving objects|Resolving deltas|Updating files|Checking out files|Filtering content):"
    r"\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"(?P<pct>\d{1,3})%")

_STAGE_LABELS = {
    "enumerating objects": "枚举对象",
    "counting objects": "统计对象",
    "compressing objects": "压缩对象",
    "receiving objects": "下载对象",
    "resolving deltas": "解析增量",
    "updating files": "检出文件",
    "checking out files": "检出文件",
    "filtering content": "下载大文件",
}


class BadRepoUrl(ValueError):
    """The address is not a remote git URL team-bot will clone.

    Attributes:
        code: API error code.
    """

    def __init__(self, code: str) -> None:
        """Stores the machine-readable error code."""
        super().__init__(code)
        self.code = code


@dataclass
class CloneProgress:
    """In-memory progress snapshot for a running ``git clone``."""

    stage: str = "连接仓库"
    percent: int | None = None
    detail: str = ""
    started_at: float = field(default_factory=time.monotonic)
    shallow: bool = False

    def as_dict(self) -> dict[str, object]:
        """Serializes progress for API responses."""
        return {
            "stage": self.stage,
            "percent": self.percent,
            "detail": self.detail,
            "elapsed_seconds": max(0, int(time.monotonic() - self.started_at)),
            "shallow": self.shallow,
        }


ProgressCallback = Callable[[str, int | None, str], None]


def parse_clone_progress(raw_line: str) -> tuple[str, int | None, str] | None:
    """Extracts ``(stage_label, percent, detail)`` from a ``git clone --progress`` line."""
    line = _ANSI_RE.sub("", raw_line).strip()
    if not line:
        return None
    m = _STAGE_RE.match(line)
    if not m:
        return None
    stage = _STAGE_LABELS.get(m["stage"].lower(), m["stage"])
    rest = m["rest"].strip()
    pct_match = _PERCENT_RE.search(rest)
    percent: int | None = None
    if pct_match:
        percent = min(100, max(0, int(pct_match.group("pct"))))
        detail = rest[pct_match.end() :].strip()
    else:
        detail = rest
    detail = detail.removeprefix("(").strip()
    if detail.endswith(", done."):
        detail = detail[:-7].strip()
    elif detail.endswith("done."):
        detail = detail[:-5].strip()
    detail = detail.lstrip(",").strip()
    # Tidy "(5184/12345), 117 MiB | 1.1 MiB/s" into "5184/12345 · 117 MiB | 1.1 MiB/s".
    if ")" in detail and "(" not in detail:
        head, tail = detail.split(")", 1)
        tail = tail.lstrip(", ").strip()
        detail = f"{head} · {tail}" if tail else head
    return stage, percent, detail[:160]


def parse_repo_url(raw: str) -> tuple[str, str]:
    """Validates a remote git address and suggests a directory name.

    Args:
        raw: What the user typed, e.g. ``https://github.com/org/app.git`` or
            ``git@github.com:org/app.git``.

    Returns:
        ``(url, name)``: the trimmed address and its last path segment
        without ``.git``, made directory-safe.

    Raises:
        BadRepoUrl: ``invalid_repo_url`` or ``repo_url_has_secret``.
    """
    url = raw.strip()
    if not url or url.startswith("-") or any(c.isspace() for c in url):
        raise BadRepoUrl("invalid_repo_url")
    if m := _SCP_RE.match(url):
        path = m["path"]
    else:
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http", "ssh") or not parts.hostname:
            raise BadRepoUrl("invalid_repo_url")
        if parts.password is not None or (parts.scheme != "ssh" and parts.username):
            raise BadRepoUrl("repo_url_has_secret")
        path = parts.path
    path = path.strip("/")
    if not path or not _SAFE_PATH_RE.match(path) or ".." in path.split("/"):
        raise BadRepoUrl("invalid_repo_url")
    name = path.rsplit("/", 1)[-1].removesuffix(".git")
    name = _NAME_RE.sub("-", name).strip(".-") or "repo"
    return url, name[:64]


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        # Never wait for a password prompt; private repos need server credentials.
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https:http:ssh",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new",
    )
    return env


async def git_clone(
    url: str,
    dest: Path,
    *,
    shallow: bool = False,
    on_progress: ProgressCallback | None = None,
) -> None:
    """Runs ``git clone`` of ``url`` into ``dest`` (which must not exist).

    A failed clone removes ``dest`` again; only call it on a directory
    team-bot owns (the staging directory of :class:`Cloner`).

    Args:
        url: Validated remote git URL.
        dest: Non-existent staging destination directory.
        shallow: Pass ``--depth 1`` to fetch only the latest commit.
        on_progress: Optional callback invoked with ``(stage, percent, detail)``
            as ``git clone --progress`` streams status lines on stderr.

    Raises:
        RuntimeError: git is missing, the clone failed or timed out; the
            message is meant for the user.
    """
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("服务器上没有安装 git")
    argv = [git, "clone", "--progress"]
    if shallow:
        argv += ["--depth", "1"]
    argv += ["--", url, str(dest)]
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env=_git_env(),
    )
    error_lines: list[str] = []
    all_lines: list[str] = []

    def handle_line(raw: str) -> None:
        cleaned = _ANSI_RE.sub("", raw).strip()
        if not cleaned:
            return
        parsed = parse_clone_progress(cleaned)
        if parsed is not None:
            if on_progress is not None:
                on_progress(*parsed)
            return
        all_lines.append(cleaned)
        if not cleaned.startswith(("Cloning into ", "Warning: Permanently added ")):
            error_lines.append(cleaned)
            if len(error_lines) > 20:
                del error_lines[:-20]

    async def read_stderr() -> None:
        assert proc.stderr is not None
        buf = ""
        while chunk := await proc.stderr.read(4096):
            buf += chunk.decode(errors="replace")
            parts = re.split(r"[\r\n]+", buf)
            buf = parts.pop()
            for part in parts:
                handle_line(part)
        if buf:
            handle_line(buf)

    try:
        async with asyncio.timeout(CLONE_TIMEOUT):
            await read_stderr()
            await proc.wait()
    except TimeoutError:
        proc.kill()
        await proc.wait()
        shutil.rmtree(dest, ignore_errors=True)
        hint = "（仓库较大时可点「浅克隆重试」只拉取最新提交）" if not shallow else ""
        raise RuntimeError(f"clone 超过 {CLONE_TIMEOUT // 60} 分钟，已中止{hint}") from None
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        shutil.rmtree(dest, ignore_errors=True)
        raise
    if proc.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        picked = error_lines[-4:] or all_lines[-4:]
        raise RuntimeError("\n".join(picked)[:900] or f"git clone 退出码 {proc.returncode}")


Clone = Callable[..., Awaitable[None]]


class Cloner:
    """Runs repo clones as background tasks and records their outcome."""

    def __init__(self, state, clone: Clone = git_clone) -> None:
        """Creates a cloner bound to the application state."""
        self._state = state
        self.clone = clone
        self._tasks: dict[int, asyncio.Task] = {}
        self._progress: dict[int, CloneProgress] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Sets the server loop clones run on (routes call :meth:`submit` from threads)."""
        self._loop = loop

    def progress(self, repo_id: int) -> CloneProgress | None:
        """Live progress of ``repo_id`` while its clone is running."""
        return self._progress.get(repo_id)

    def recover(self, session: Session) -> None:
        """Marks clones cut short by a restart as failed, so they can be retried."""
        for repo in session.scalars(select(Repo).where(Repo.status == "cloning")):
            repo.status, repo.error = "failed", "服务重启，clone 被中断，请重试"
            shutil.rmtree(staging_dir(Path(repo.path), repo.id), ignore_errors=True)
        session.commit()

    def submit(self, repo_id: int, url: str, dest: Path, *, shallow: bool = False) -> None:
        """Starts cloning ``url`` into ``dest`` for the repo row ``repo_id``.

        Safe to call from any thread once :meth:`bind` has run.
        """
        if self._loop is None:
            raise RuntimeError("Cloner is not bound to a loop")
        self._progress[repo_id] = CloneProgress(shallow=shallow)
        self._loop.call_soon_threadsafe(self._start, repo_id, url, dest, shallow)

    def cancel(self, repo_id: int) -> None:
        """Cancels a running clone task for ``repo_id``, if any."""
        self._progress.pop(repo_id, None)
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._cancel_on_loop, repo_id)

    def _cancel_on_loop(self, repo_id: int) -> None:
        task = self._tasks.get(repo_id)
        if task is not None and not task.done():
            task.cancel()

    def _start(self, repo_id: int, url: str, dest: Path, shallow: bool) -> None:
        task = asyncio.get_running_loop().create_task(self._run(repo_id, url, dest, shallow))
        self._tasks[repo_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(repo_id, None))

    async def drain(self) -> None:
        """Waits for every running clone (tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    async def shutdown(self) -> None:
        """Cancels running clones; :meth:`recover` marks them failed next start."""
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    async def _invoke_clone(
        self, url: str, staging: Path, shallow: bool, on_progress: ProgressCallback
    ) -> None:
        params = inspect.signature(self.clone).parameters
        kwargs: dict[str, object] = {}
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if has_varkw or "shallow" in params:
            kwargs["shallow"] = shallow
        if has_varkw or "on_progress" in params:
            kwargs["on_progress"] = on_progress
        await self.clone(url, staging, **kwargs)

    async def _run(self, repo_id: int, url: str, dest: Path, shallow: bool) -> None:
        # Clone next to the target and move it in only when complete, so an
        # interrupted clone never leaves a half-filled repo at ``dest``.
        staging = staging_dir(dest, repo_id)
        shutil.rmtree(staging, ignore_errors=True)
        prog = self._progress.setdefault(repo_id, CloneProgress(shallow=shallow))

        def on_progress(stage: str, percent: int | None, detail: str) -> None:
            prog.stage = stage
            prog.percent = percent
            prog.detail = detail

        try:
            await self._invoke_clone(url, staging, shallow, on_progress)
            if dest.exists():
                raise RuntimeError(f"目标目录 {dest} 已存在")
            staging.rename(dest)
        except asyncio.CancelledError:
            shutil.rmtree(staging, ignore_errors=True)
            self._progress.pop(repo_id, None)
            raise
        except Exception as exc:  # noqa: BLE001 - shown on the repo
            status, error = "failed", str(exc)[:1000] or type(exc).__name__
        else:
            status, error = "ready", None
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            self._progress.pop(repo_id, None)
        with self._state.session_factory() as session:
            repo = session.get(Repo, repo_id)
            if repo is not None:
                repo.status, repo.error = status, error
                session.commit()


def staging_dir(dest: Path, repo_id: int) -> Path:
    """Where the clone for repo ``repo_id`` runs before it moves to ``dest``."""
    return dest.parent / f".team-bot-clone-{repo_id}"
