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
from team_bot.projects.service import check_name, git_init, resolve_existing_dir

router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectIn(BaseModel):
    """Creates a project; without ``path`` it lives under the projects root."""

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    path: str | None = Field(default=None, max_length=1024)


class ProjectPatch(BaseModel):
    """Editable project fields."""

    description: str | None = Field(default=None, max_length=500)
    danger_config: dict | None = None


class RepoIn(BaseModel):
    """Attaches a repo: an existing directory, or a new one created in the project."""

    name: str = Field(min_length=1, max_length=64)
    path: str | None = Field(default=None, max_length=1024)


class RepoOut(BaseModel):
    """A repo attached to a project."""

    id: int
    name: str
    path: str
    is_git: bool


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


def project_out(session: Session, project: Project, user: User) -> ProjectOut:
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
        repos=[
            RepoOut(id=r.id, name=r.name, path=r.path, is_git=(Path(r.path) / ".git").exists())
            for r in repos
        ],
        created_at=project.created_at,
    )


@router.get("")
def list_projects(session: SessionDep, user: CurrentUser) -> list[ProjectOut]:
    """Lists projects the user owns or joined through a group chat."""
    ids = accessible_project_ids(session, user)
    rows = session.scalars(select(Project).where(Project.id.in_(ids)).order_by(Project.name))
    return [project_out(session, p, user) for p in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectIn, request: Request, session: SessionDep, user: CurrentUser
) -> ProjectOut:
    """Creates a project directory (``git init``) or adopts an existing one."""
    name = check_name(body.name.strip())
    if session.scalar(select(Project).where(Project.owner_id == user.id, Project.name == name)):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="project_exists")
    root = Path(request.app.state.settings.projects_root).expanduser()
    if body.path:
        path = resolve_existing_dir(body.path, root, user)
    else:
        path = (root / name).resolve()
        git_init(path)
    project = Project(owner_id=user.id, name=name, description=body.description, path=str(path))
    session.add(project)
    session.flush()
    if not body.path:
        session.add(Repo(project_id=project.id, name=name, path=str(path)))
    session.commit()
    return project_out(session, project, user)


@router.get("/{project_id}")
def get_project(project_id: int, session: SessionDep, user: CurrentUser) -> ProjectOut:
    """Returns one project."""
    return project_out(session, get_accessible_project(session, project_id, user), user)


@router.patch("/{project_id}")
def update_project(
    project_id: int, body: ProjectPatch, session: SessionDep, user: CurrentUser
) -> ProjectOut:
    """Updates the description or project-level danger rules (owner only)."""
    project = get_owned_project(session, project_id, user)
    if body.description is not None:
        project.description = body.description
    if body.danger_config is not None:
        project.danger_config = body.danger_config
    session.commit()
    return project_out(session, project, user)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Deletes the project record and its chats; files on disk are kept."""
    session.delete(get_owned_project(session, project_id, user))
    session.commit()


@router.post("/{project_id}/repos", status_code=status.HTTP_201_CREATED)
def add_repo(project_id: int, body: RepoIn, session: SessionDep, user: CurrentUser) -> RepoOut:
    """Attaches an existing directory, or creates ``<project>/<name>`` with ``git init``."""
    project = get_owned_project(session, project_id, user)
    name = check_name(body.name.strip())
    base = Path(project.path)
    if body.path:
        path = resolve_existing_dir(body.path, base, user)
    else:
        path = (base / name).resolve()
        git_init(path)
    if session.scalar(select(Repo).where(Repo.project_id == project.id, Repo.path == str(path))):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="repo_exists")
    repo = Repo(project_id=project.id, name=name, path=str(path))
    session.add(repo)
    session.commit()
    return RepoOut(id=repo.id, name=repo.name, path=repo.path, is_git=(path / ".git").exists())


@router.delete("/{project_id}/repos/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_repo(project_id: int, repo_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Detaches a repo (files are kept)."""
    project = get_owned_project(session, project_id, user)
    repo = session.get(Repo, repo_id)
    if repo is None or repo.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="repo_not_found")
    session.delete(repo)
    session.commit()
