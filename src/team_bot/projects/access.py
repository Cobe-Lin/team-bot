"""Project access checks shared by several routers."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Chat, ChatMember, Project, User


def accessible_project_ids(session: Session, user: User):
    """Select of project ids the user owns or reaches through a group chat."""
    via_chats = (
        select(Chat.project_id)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(ChatMember.user_id == user.id, Chat.project_id.is_not(None))
    )
    owned = select(Project.id).where(Project.owner_id == user.id)
    return owned.union(via_chats)


def can_access_project(session: Session, project: Project, user: User) -> bool:
    """Whether ``user`` may use ``project``: its owner or a member of one of its chats."""
    if project.owner_id == user.id:
        return True
    return (
        session.scalar(
            select(ChatMember.id)
            .join(Chat, Chat.id == ChatMember.chat_id)
            .where(Chat.project_id == project.id, ChatMember.user_id == user.id)
            .limit(1)
        )
        is not None
    )


def get_accessible_project(session: Session, project_id: int, user: User) -> Project:
    """Loads a project the user can access.

    Raises:
        HTTPException: 404 if missing or not accessible.
    """
    project = session.get(Project, project_id)
    if project is None or not can_access_project(session, project, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="project_not_found")
    return project


def get_owned_project(session: Session, project_id: int, user: User) -> Project:
    """Loads a project the user can manage (owner).

    Raises:
        HTTPException: 404 if inaccessible, 403 if accessible but not owned.
    """
    project = get_accessible_project(session, project_id, user)
    if project.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    return project
