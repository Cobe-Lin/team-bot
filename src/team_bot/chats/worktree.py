"""Per-bot git worktrees, so several bots can change one repo at the same time.

A bot whose group membership has ``worktree`` on does not work in the shared
checkout of its repos. Each repo instead gets a ``git worktree`` under
``<home>/worktrees/chat-<chat>/bot-<bot>/<repo>``, on the branch
``team-bot/chat-<chat>-bot-<bot>`` started from the repo's HEAD. Branches are
never deleted by team-bot, so commits survive a worktree being removed; a
worktree with uncommitted changes is never removed either.
"""

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from team_bot.models import Repo

log = logging.getLogger(__name__)

GIT_TIMEOUT = 120
"""Seconds a single git command may take."""


class WorktreeError(Exception):
    """A worktree could not be set up or removed.

    Attributes:
        code: API error code.
    """

    def __init__(self, code: str, message: str):
        """Sets the API error code and the message shown to the user."""
        super().__init__(message)
        self.code = code


@dataclass
class Worktree:
    """A bot's worktree of one repo.

    Attributes:
        repo: The repo it was made from.
        path: The worktree directory.
        branch: Branch checked out in it.
        git_dir: The repo's common git directory, where commits are written.
    """

    repo: Repo
    path: Path
    branch: str
    git_dir: str


def member_dir(home: Path, chat_id: int, bot_id: int) -> Path:
    """Directory holding one bot's worktrees for one chat."""
    return home / "worktrees" / f"chat-{chat_id}" / f"bot-{bot_id}"


def branch_name(chat_id: int, bot_id: int) -> str:
    """Branch a bot's worktrees use in one chat."""
    return f"team-bot/chat-{chat_id}-bot-{bot_id}"


def _git(cwd: str | Path, *args: str) -> subprocess.CompletedProcess:
    git = shutil.which("git")
    if git is None:
        raise WorktreeError("worktree_failed", "服务器上没有安装 git")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        return subprocess.run(
            [git, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorktreeError("worktree_failed", f"git {args[0]} 失败：{exc}") from exc


def _tail(proc: subprocess.CompletedProcess) -> str:
    lines = [ln for ln in (proc.stderr or proc.stdout or "").splitlines() if ln.strip()]
    return "\n".join(lines[-3:])[:500] or f"退出码 {proc.returncode}"


def _paths(home: Path, chat_id: int, bot_id: int, repos: list[Repo]) -> dict[int, Path]:
    """Worktree directory per repo id; names that clash get the repo id appended."""
    base = member_dir(home, chat_id, bot_id)
    names = [r.name for r in repos]
    return {
        r.id: base / (r.name if names.count(r.name) == 1 else f"{r.name}-{r.id}") for r in repos
    }


def check_repo(repo: Repo) -> str:
    """Checks that ``repo`` can host worktrees.

    Returns:
        The repo's common git directory, absolute.

    Raises:
        WorktreeError: ``repo_not_ready``, ``repo_not_git`` or ``repo_no_commits``.
    """
    if repo.status != "ready" or not Path(repo.path).is_dir():
        raise WorktreeError("repo_not_ready", f"仓库 {repo.name} 还不可用")
    top = _git(repo.path, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != Path(repo.path).resolve():
        raise WorktreeError("repo_not_git", f"{repo.name} 不是 git 仓库")
    if _git(repo.path, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        raise WorktreeError("repo_no_commits", f"{repo.name} 还没有任何提交")
    common = _git(repo.path, "rev-parse", "--git-common-dir").stdout.strip()
    return str((Path(repo.path) / common).resolve())


def _is_worktree_of(path: Path, git_dir: str) -> bool:
    if not (path / ".git").exists():
        return False
    proc = _git(path, "rev-parse", "--git-common-dir")
    return proc.returncode == 0 and str((path / proc.stdout.strip()).resolve()) == git_dir


def ensure(home: Path, chat_id: int, bot_id: int, repos: list[Repo]) -> list[Worktree]:
    """Creates any missing worktrees of ``repos`` for a bot in a chat.

    Existing worktrees are left as they are, so the bot keeps its changes.

    Raises:
        WorktreeError: A repo cannot host worktrees, or ``git worktree add`` failed.
    """
    branch = branch_name(chat_id, bot_id)
    paths = _paths(home, chat_id, bot_id, repos)
    result = []
    for repo in repos:
        git_dir = check_repo(repo)
        path = paths[repo.id]
        if not _is_worktree_of(path, git_dir):
            if path.exists():
                raise WorktreeError("worktree_failed", f"{path} 已存在且不是 {repo.name} 的工作区")
            path.parent.mkdir(parents=True, exist_ok=True)
            # A worktree directory deleted by hand still blocks its branch until pruned.
            _git(repo.path, "worktree", "prune")
            has_branch = _git(repo.path, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
            if has_branch.returncode == 0:
                proc = _git(repo.path, "worktree", "add", "--", str(path), branch)
            else:
                proc = _git(repo.path, "worktree", "add", "-b", branch, "--", str(path), "HEAD")
            if proc.returncode != 0:
                raise WorktreeError("worktree_failed", f"{repo.name}：{_tail(proc)}")
        result.append(Worktree(repo, path, branch, git_dir))
    return result


def remove(home: Path, chat_id: int, bot_id: int, repos: list[Repo]) -> list[str]:
    """Removes a bot's worktrees of ``repos``; the branch stays in each repo.

    A worktree with uncommitted changes is kept.

    Returns:
        Names of the repos whose worktree was kept because it has changes.
    """
    kept = []
    for repo in repos:
        path = _paths(home, chat_id, bot_id, repos)[repo.id]
        if not path.exists():
            continue
        proc = _git(repo.path, "worktree", "remove", "--", str(path))
        if proc.returncode != 0:
            log.info("worktree %s kept: %s", path, _tail(proc))
            kept.append(repo.name)
    base = member_dir(home, chat_id, bot_id)
    for d in (base, base.parent):
        try:
            d.rmdir()
        except OSError:
            break
    return kept
