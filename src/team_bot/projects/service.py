"""Filesystem helpers for projects and repos."""

import logging
import re
import shutil
import subprocess
from pathlib import Path

from fastapi import HTTPException, status

from team_bot.models import Project, User

logger = logging.getLogger(__name__)

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def check_name(name: str) -> str:
    """Validates a directory-safe project or repo name.

    Raises:
        HTTPException: 422 ``invalid_name``.
    """
    if not NAME_RE.match(name) or name in {".", ".."}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_name")
    return name


def git_init(path: Path) -> None:
    """Creates ``path`` and runs ``git init`` unless it is already a repository."""
    path.mkdir(parents=True, exist_ok=True)
    if (path / ".git").exists():
        return
    git = shutil.which("git")
    if git is None:
        logger.warning("git not found; %s created without a repository", path)
        return
    subprocess.run([git, "init", "-q"], cwd=path, check=False, capture_output=True)


def is_within(path: Path, root: Path) -> bool:
    """Whether ``path`` is ``root`` or inside it, after resolving symlinks."""
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def resolve_existing_dir(raw: str, base: Path, user: User) -> Path:
    """Resolves a user-supplied directory for a project or repo.

    Relative paths are taken from ``base``. Non-admins may only point inside
    ``base``; admins (the machine's operator) may attach any directory.

    Raises:
        HTTPException: 422 ``path_not_found`` or 403 ``path_not_allowed``.
    """
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    path = path.resolve()
    if not user.is_admin and not is_within(path, base):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="path_not_allowed")
    if not path.is_dir():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="path_not_found")
    return path


def project_dir(project: Project) -> Path:
    """The project's root directory."""
    return Path(project.path)
