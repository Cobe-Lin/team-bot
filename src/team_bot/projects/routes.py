"""Project API: quick-create projects and attach local repos."""

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.models import Project, Repo, User
from team_bot.projects.access import (
    accessible_project_ids,
    get_accessible_project,
    get_owned_project,
)
from team_bot.projects.clone import BadRepoUrl, Cloner, parse_repo_url
from team_bot.projects.service import NAME_RE, check_name, git_init, resolve_existing_dir
from team_bot.projects.ssh_key import ensure_ssh_key, read_ssh_key, test_ssh_host

router = APIRouter(prefix="/api/projects", tags=["projects"])


class RepoIn(BaseModel):
    """Attaches a repo in one of three ways.

    * ``url``: cloned in the background into ``<project>/<name>``; ``name``
      defaults to the last part of the address.
    * ``path``: an existing directory.
    * neither: a new empty repo ``<project>/<name>`` (``git init``).
    """

    name: str | None = Field(default=None, max_length=64)
    url: str | None = Field(default=None, max_length=1024)
    path: str | None = Field(default=None, max_length=1024)
    shallow: bool = False


class RetryCloneIn(BaseModel):
    """Options when retrying a failed clone."""

    shallow: bool = False


class ProjectIn(BaseModel):
    """Creates a project.

    ``name`` is shown in the UI; ``dir`` is the folder under the projects
    root (defaults to ``name`` when that is directory-safe). With ``path`` an
    existing directory is adopted instead. Without ``repos`` a new project
    directory is itself the one repo; with them, each becomes a subfolder.
    """

    name: str = Field(min_length=1, max_length=64)
    dir: str | None = Field(default=None, max_length=64)
    description: str = Field(default="", max_length=500)
    path: str | None = Field(default=None, max_length=1024)
    repos: list[RepoIn] = Field(default_factory=list, max_length=20)


class ProjectPatch(BaseModel):
    """Editable project fields."""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    danger_config: dict | None = None


class CloneProgressOut(BaseModel):
    """Live progress of a running ``git clone``."""

    stage: str
    percent: int | None = None
    detail: str = ""
    elapsed_seconds: int = 0
    shallow: bool = False


class RepoOut(BaseModel):
    """A repo attached to a project."""

    id: int
    name: str
    path: str
    is_git: bool
    url: str | None
    status: str
    error: str | None
    clone_progress: CloneProgressOut | None = None


def repo_out(repo: Repo, cloner: Cloner | None = None) -> RepoOut:
    """Serializes a repo."""
    prog = cloner.progress(repo.id) if (cloner is not None and repo.status == "cloning") else None
    return RepoOut(
        id=repo.id,
        name=repo.name,
        path=repo.path,
        is_git=(Path(repo.path) / ".git").exists(),
        url=repo.url,
        status=repo.status,
        error=repo.error,
        clone_progress=CloneProgressOut(**prog.as_dict()) if prog is not None else None,
    )


class ProjectOut(BaseModel):
    """A project with its repos."""

    id: int
    name: str
    description: str
    path: str
    owner_id: int
    owner_name: str
    is_owner: bool
    danger_config: dict
    repos: list[RepoOut]
    created_at: datetime


def project_out(
    session: Session, project: Project, user: User, cloner: Cloner | None = None
) -> ProjectOut:
    """Serializes a project for ``user``."""
    repos = session.scalars(select(Repo).where(Repo.project_id == project.id).order_by(Repo.id))
    owner = session.get(User, project.owner_id)
    return ProjectOut(
        id=project.id,
        name=project.name,
        description=project.description,
        path=project.path,
        owner_id=project.owner_id,
        owner_name=owner.display_name if owner else "",
        is_owner=project.owner_id == user.id,
        danger_config=project.danger_config or {},
        repos=[repo_out(r, cloner) for r in repos],
        created_at=project.created_at,
    )


class SshKeyOut(BaseModel):
    """Public metadata for the server's default SSH key."""

    exists: bool
    key_type: str | None = None
    public_key: str | None = None
    fingerprint: str | None = None


class SshTestIn(BaseModel):
    """Host or Git URL to test SSH key authentication against."""

    host: str = Field(min_length=1, max_length=512)


class SshTestOut(BaseModel):
    """Outcome of ``ssh -T git@<host>``."""

    ok: bool
    host: str
    message: str


@router.get("/ssh-key", response_model=SshKeyOut)
def get_ssh_key(_: CurrentUser) -> SshKeyOut:
    """Returns the server's default SSH public key, if one exists."""
    info = read_ssh_key()
    return SshKeyOut(
        exists=info.exists,
        key_type=info.key_type,
        public_key=info.public_key,
        fingerprint=info.fingerprint,
    )


@router.post("/ssh-key", response_model=SshKeyOut)
async def create_ssh_key(_: CurrentUser) -> SshKeyOut:
    """Generates a passwordless ``~/.ssh/id_ed25519`` keypair when none exists."""
    try:
        info = await ensure_ssh_key()
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return SshKeyOut(
        exists=info.exists,
        key_type=info.key_type,
        public_key=info.public_key,
        fingerprint=info.fingerprint,
    )


@router.post("/ssh-key/test", response_model=SshTestOut)
async def test_ssh_key(body: SshTestIn, _: CurrentUser) -> SshTestOut:
    """Tests whether the server's SSH key can authenticate with ``body.host``."""
    try:
        ok, host, message = await test_ssh_host(body.host)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return SshTestOut(ok=ok, host=host, message=message)


@router.get("")
def list_projects(request: Request, session: SessionDep, user: CurrentUser) -> list[ProjectOut]:
    """Lists projects the user owns or joined through a group chat."""
    ids = accessible_project_ids(session, user)
    rows = session.scalars(select(Project).where(Project.id.in_(ids)).order_by(Project.name))
    cloner = request.app.state.cloner
    return [project_out(session, p, user, cloner) for p in rows]


def _project_name(raw: str) -> str:
    name = raw.strip()
    if not name or any(c in name for c in "\r\n\t"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_project_name")
    return name


def _plan_repo(
    session: Session, base: Path, body: RepoIn, user: User
) -> tuple[str, Path, str | None]:
    """Checks a repo request without touching disk; returns ``(name, path, url)``.

    Raises:
        HTTPException: Bad name, address or path, or the target already exists.
    """
    url = None
    if body.url and body.url.strip():
        try:
            url, suggested = parse_repo_url(body.url)
        except BadRepoUrl as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.code) from exc
        name = check_name((body.name or "").strip() or suggested)
        path = (base / name).resolve()
        if path.exists():
            raise HTTPException(status.HTTP_409_CONFLICT, detail="repo_dir_exists")
        return name, path, url
    if not (body.name or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="repo_name_required")
    name = check_name(body.name.strip())
    if body.path:
        return name, resolve_existing_dir(body.path, base, user), None
    return name, (base / name).resolve(), None


def _attach_repo(
    request: Request,
    session: Session,
    project: Project,
    plan: tuple[str, Path, str | None],
    body: RepoIn,
) -> Repo:
    """Creates the repo row and its directory, or starts its clone."""
    name, path, url = plan
    if session.scalar(select(Repo).where(Repo.project_id == project.id, Repo.path == str(path))):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="repo_exists")
    repo = Repo(project_id=project.id, name=name, path=str(path), url=url)
    if url:
        repo.status = "cloning"
    elif not body.path:
        git_init(path)
    session.add(repo)
    session.flush()
    return repo


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectIn, request: Request, session: SessionDep, user: CurrentUser
) -> ProjectOut:
    """Creates a project directory, or adopts an existing one, with its repos."""
    name = _project_name(body.name)
    if session.scalar(select(Project).where(Project.owner_id == user.id, Project.name == name)):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="project_exists")
    root = Path(request.app.state.settings.projects_root).expanduser()
    if body.path:
        path = resolve_existing_dir(body.path, root, user)
    else:
        dir_name = (body.dir or "").strip() or name
        if not NAME_RE.match(dir_name):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="invalid_name" if body.dir else "dir_required",
            )
        path = (root / check_name(dir_name)).resolve()
        if path.exists():
            raise HTTPException(status.HTTP_409_CONFLICT, detail="dir_exists")
    # Check every repo before creating anything, so a bad one leaves no half project.
    plans = [_plan_repo(session, path, r, user) for r in body.repos]
    if len({p[1] for p in plans}) < len(plans):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="duplicate_repo")
    if body.path:
        pass
    elif plans:
        path.mkdir(parents=True)
    else:
        git_init(path)
    project = Project(owner_id=user.id, name=name, description=body.description, path=str(path))
    session.add(project)
    session.flush()
    if not body.path and not plans:
        session.add(Repo(project_id=project.id, name=path.name, path=str(path)))
    repos = [
        _attach_repo(request, session, project, p, r)
        for p, r in zip(plans, body.repos, strict=True)
    ]
    session.commit()
    cloner = request.app.state.cloner
    for repo, req_repo in zip(repos, body.repos, strict=True):
        if repo.url:
            cloner.submit(repo.id, repo.url, Path(repo.path), shallow=req_repo.shallow)
    return project_out(session, project, user, cloner)


@router.get("/{project_id}")
def get_project(
    project_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> ProjectOut:
    """Returns one project."""
    return project_out(
        session, get_accessible_project(session, project_id, user), user, request.app.state.cloner
    )


@router.patch("/{project_id}")
def update_project(
    project_id: int, body: ProjectPatch, request: Request, session: SessionDep, user: CurrentUser
) -> ProjectOut:
    """Updates the name, description or project-level danger rules (owner only)."""
    project = get_owned_project(session, project_id, user)
    if body.name is not None:
        name = _project_name(body.name)
        clash = select(Project).where(
            Project.owner_id == project.owner_id, Project.name == name, Project.id != project.id
        )
        if session.scalar(clash):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="project_exists")
        project.name = name
    if body.description is not None:
        project.description = body.description
    if body.danger_config is not None:
        project.danger_config = body.danger_config
    session.commit()
    return project_out(session, project, user, request.app.state.cloner)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> None:
    """Deletes the project record and its chats; files on disk are kept."""
    project = get_owned_project(session, project_id, user)
    for r in session.scalars(select(Repo).where(Repo.project_id == project.id)):
        request.app.state.cloner.cancel(r.id)
    session.delete(project)
    session.commit()


@router.post("/{project_id}/repos", status_code=status.HTTP_201_CREATED)
def add_repo(
    project_id: int, body: RepoIn, request: Request, session: SessionDep, user: CurrentUser
) -> RepoOut:
    """Attaches a repo: clone an address, adopt a directory, or create an empty one."""
    project = get_owned_project(session, project_id, user)
    plan = _plan_repo(session, Path(project.path), body, user)
    repo = _attach_repo(request, session, project, plan, body)
    session.commit()
    cloner = request.app.state.cloner
    if repo.url:
        cloner.submit(repo.id, repo.url, Path(repo.path), shallow=body.shallow)
    return repo_out(repo, cloner)


@router.post("/{project_id}/repos/{repo_id}/clone")
def retry_clone(
    project_id: int,
    repo_id: int,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
    body: RetryCloneIn | None = None,
) -> RepoOut:
    """Clones a repo whose earlier clone failed again."""
    project = get_owned_project(session, project_id, user)
    repo = session.get(Repo, repo_id)
    if repo is None or repo.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="repo_not_found")
    if not repo.url or repo.status != "failed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="not_retryable")
    if Path(repo.path).exists():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="repo_dir_exists")
    repo.status, repo.error = "cloning", None
    session.commit()
    cloner = request.app.state.cloner
    cloner.submit(repo.id, repo.url, Path(repo.path), shallow=bool(body and body.shallow))
    return repo_out(repo, cloner)


@router.delete("/{project_id}/repos/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_repo(
    project_id: int, repo_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> None:
    """Detaches a repo (files are kept)."""
    project = get_owned_project(session, project_id, user)
    repo = session.get(Repo, repo_id)
    if repo is None or repo.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="repo_not_found")
    request.app.state.cloner.cancel(repo.id)
    session.delete(repo)
    session.commit()
