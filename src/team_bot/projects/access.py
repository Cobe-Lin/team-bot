"""Project access checks shared by several routers."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from team_bot.models import Project, User


def can_access_project(session: Session, project: Project, user: User) -> bool:
    """Whether ``user`` may use ``project`` (currently: owns it)."""
    return project.owner_id == user.id


def get_accessible_project(session: Session, project_id: int, user: User) -> Project:
    """Loads a project the user can access.

    Raises:
        HTTPException: 404 if missing or not accessible.
    """
    project = session.get(Project, project_id)
    if project is None or not can_access_project(session, project, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="project_not_found")
    return project
