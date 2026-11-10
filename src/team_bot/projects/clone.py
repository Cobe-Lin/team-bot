"""Clones repos added by remote address, in the background.

Only network transports are accepted (``https``, ``http``, ``ssh`` and the
scp-like ``git@host:path``), so an address can never reach a local path or
git's ``ext::`` command transport. Addresses with an embedded password or
token are refused: they would be stored in plain text; private repos use the
server's own git credentials (an SSH key or a credential helper) instead.
"""

import asyncio
import os
import re
import shutil
from collections.abc import Awaitable, Callable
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


class BadRepoUrl(ValueError):
    """The address is not a remote git URL team-bot will clone.

    Attributes:
        code: API error code.
    """

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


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


async def git_clone(url: str, dest: Path) -> None:
    """Runs ``git clone`` of ``url`` into ``dest`` (which must not exist).

    A failed clone removes ``dest`` again; only call it on a directory
    team-bot owns (the staging directory of :class:`Cloner`).

    Raises:
        RuntimeError: git is missing, the clone failed or timed out; the
            message is meant for the user.
    """
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("服务器上没有安装 git")
    proc = await asyncio.create_subprocess_exec(
        git,
        "clone",
        "--quiet",
        "--",
        url,
        str(dest),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env=_git_env(),
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), CLONE_TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError(f"clone 超过 {CLONE_TIMEOUT // 60} 分钟，已中止") from None
    if proc.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        lines = [ln for ln in err.decode(errors="replace").splitlines() if ln.strip()]
        raise RuntimeError("\n".join(lines[-4:])[:900] or f"git clone 退出码 {proc.returncode}")


Clone = Callable[[str, Path], Awaitable[None]]


class Cloner:
    """Runs repo clones as background tasks and records their outcome."""

    def __init__(self, state, clone: Clone = git_clone) -> None:
        self._state = state
        self.clone = clone
        self._tasks: dict[int, asyncio.Task] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Sets the server loop clones run on (routes call :meth:`submit` from threads)."""
        self._loop = loop

    def recover(self, session: Session) -> None:
        """Marks clones cut short by a restart as failed, so they can be retried."""
        for repo in session.scalars(select(Repo).where(Repo.status == "cloning")):
            repo.status, repo.error = "failed", "服务重启，clone 被中断，请重试"
            shutil.rmtree(staging_dir(Path(repo.path), repo.id), ignore_errors=True)
        session.commit()

    def submit(self, repo_id: int, url: str, dest: Path) -> None:
        """Starts cloning ``url`` into ``dest`` for the repo row ``repo_id``.

        Safe to call from any thread once :meth:`bind` has run.
        """
        if self._loop is None:
            raise RuntimeError("Cloner is not bound to a loop")
        self._loop.call_soon_threadsafe(self._start, repo_id, url, dest)

    def _start(self, repo_id: int, url: str, dest: Path) -> None:
        task = asyncio.get_running_loop().create_task(self._run(repo_id, url, dest))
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
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def _run(self, repo_id: int, url: str, dest: Path) -> None:
        # Clone next to the target and move it in only when complete, so an
        # interrupted clone never leaves a half-filled repo at ``dest``.
        staging = staging_dir(dest, repo_id)
        shutil.rmtree(staging, ignore_errors=True)
        try:
            await self.clone(url, staging)
            if dest.exists():
                raise RuntimeError(f"目标目录 {dest} 已存在")
            staging.rename(dest)
        except Exception as exc:  # noqa: BLE001 - shown on the repo
            status, error = "failed", str(exc)[:1000] or type(exc).__name__
        else:
            status, error = "ready", None
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        with self._state.session_factory() as session:
            repo = session.get(Repo, repo_id)
            if repo is not None:
                repo.status, repo.error = status, error
                session.commit()


def staging_dir(dest: Path, repo_id: int) -> Path:
    """Where the clone for repo ``repo_id`` runs before it moves to ``dest``."""
    return dest.parent / f".team-bot-clone-{repo_id}"
