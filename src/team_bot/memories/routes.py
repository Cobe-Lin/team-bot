"""Memory API: view, add, edit, delete and extract project or personal bot memories."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.bots.presets import is_background
from team_bot.bots.service import can_view_bot
from team_bot.chats.routes import get_member_chat
from team_bot.memories.service import (
    BOT_CATEGORIES,
    CATEGORY_MAX,
    CONTENT_MAX,
    PROJECT_CATEGORIES,
    TITLE_MAX,
    MemoryLimitError,
    MemoryScope,
    creator_name,
    delete_memory,
    list_memories,
    notify_memory_updated,
    save_memory,
    scope_for_chat,
    scope_label,
    update_memory,
)
from team_bot.models import Bot, Memory, Project, User
from team_bot.projects.access import can_access_project, get_accessible_project

router = APIRouter(prefix="/api", tags=["memories"])


class MemoryIn(BaseModel):
    """Creates a memory entry."""

    title: str = Field(min_length=1, max_length=TITLE_MAX)
    content: str = Field(min_length=1, max_length=CONTENT_MAX)
    category: str = Field(default="", max_length=CATEGORY_MAX)

    @field_validator("title", "content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class MemoryPatch(BaseModel):
    """Partial update of a memory entry."""

    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    content: str | None = Field(default=None, min_length=1, max_length=CONTENT_MAX)
    category: str | None = Field(default=None, max_length=CATEGORY_MAX)

    @field_validator("title", "content")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


class MemoryOut(BaseModel):
    """One persisted memory entry."""

    id: int
    scope: Literal["project", "bot"]
    project_id: int | None
    bot_id: int | None
    category: str
    title: str
    content: str
    source: Literal["manual", "bot", "auto"]
    created_by_name: str | None
    created_at: datetime
    updated_at: datetime


class MemoryListOut(BaseModel):
    """A memory store's metadata and entries."""

    scope: Literal["project", "bot"]
    scope_label: str
    project_id: int | None
    bot_id: int | None
    categories: list[str]
    items: list[MemoryOut]


class MemoryExtractOut(BaseModel):
    """Result of an on-demand extraction for a chat."""

    added: int
    updated: int
    deleted: int
    items: list[MemoryOut]


def memory_out(session: Session, memory: Memory) -> MemoryOut:
    """Serializes ``memory``."""
    return MemoryOut(
        id=memory.id,
        scope=memory.scope,
        project_id=memory.project_id,
        bot_id=memory.bot_id,
        category=memory.category or "",
        title=memory.title,
        content=memory.content,
        source=memory.source,
        created_by_name=creator_name(session, memory),
        created_at=memory.created_at,
        updated_at=memory.updated_at,
    )


def _list_out(session: Session, scope: MemoryScope) -> MemoryListOut:
    items = [memory_out(session, m) for m in list_memories(session, scope)]
    cats = list(PROJECT_CATEGORIES if scope.scope == "project" else BOT_CATEGORIES)
    return MemoryListOut(
        scope=scope.scope,
        scope_label=scope_label(session, scope),
        project_id=scope.project_id,
        bot_id=scope.bot_id,
        categories=cats,
        items=items,
    )


def _create_in_scope(
    request: Request,
    session: Session,
    scope: MemoryScope,
    body: MemoryIn,
    user: User,
    chat_id: int | None = None,
) -> MemoryOut:
    try:
        memory, _ = save_memory(
            session,
            scope,
            title=body.title,
            content=body.content,
            category=body.category,
            source="manual",
            user_id=user.id,
            chat_id=chat_id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except MemoryLimitError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="memory_limit_reached") from exc
    session.commit()
    notify_memory_updated(session, request.app.state.hub, scope, chat_id=chat_id)
    return memory_out(session, memory)


def _chat_scope(session: Session, chat_id: int, user: User) -> tuple[int, MemoryScope]:
    chat, _ = get_member_chat(session, chat_id, user)
    scope = scope_for_chat(session, chat)
    if scope is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="memory_unavailable")
    return chat.id, scope


def _bot_scope(session: Session, bot_id: int, user: User) -> MemoryScope:
    bot = session.get(Bot, bot_id)
    if bot is None or is_background(bot) or not can_view_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="bot_not_found")
    return MemoryScope("bot", user_id=user.id, bot_id=bot.id)


def _editable_memory(session: Session, memory_id: int, user: User) -> tuple[Memory, MemoryScope]:
    memory = session.get(Memory, memory_id)
    if memory is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="memory_not_found")
    if memory.scope == "project":
        project = session.get(Project, memory.project_id) if memory.project_id else None
        if project is None or not can_access_project(session, project, user):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="memory_not_found")
        return memory, MemoryScope("project", project_id=project.id)
    if memory.scope == "bot" and memory.user_id == user.id and memory.bot_id is not None:
        return memory, MemoryScope("bot", user_id=memory.user_id, bot_id=memory.bot_id)
    raise HTTPException(status.HTTP_404_NOT_FOUND, detail="memory_not_found")


@router.get("/chats/{chat_id}/memories", response_model=MemoryListOut)
def list_chat_memories(chat_id: int, session: SessionDep, user: CurrentUser) -> MemoryListOut:
    """Lists project memories (for groups) or personal bot memories (for DMs)."""
    _, scope = _chat_scope(session, chat_id, user)
    return _list_out(session, scope)


@router.post(
    "/chats/{chat_id}/memories", response_model=MemoryOut, status_code=status.HTTP_201_CREATED
)
def create_chat_memory(
    chat_id: int, body: MemoryIn, request: Request, session: SessionDep, user: CurrentUser
) -> MemoryOut:
    """Adds a manual memory entry to the chat's automatic memory scope."""
    cid, scope = _chat_scope(session, chat_id, user)
    return _create_in_scope(request, session, scope, body, user, chat_id=cid)


@router.post("/chats/{chat_id}/memories/extract", response_model=MemoryExtractOut)
async def extract_chat_memories(
    chat_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> MemoryExtractOut:
    """Runs immediate memory extraction over recent messages of ``chat_id``."""
    cid, scope = _chat_scope(session, chat_id, user)
    result = await request.app.state.memory_extractor.extract_chat(
        cid, force_recent=True, user_id=user.id
    )
    if result.error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=result.error)
    session.expire_all()
    items = [memory_out(session, m) for m in list_memories(session, scope)]
    return MemoryExtractOut(
        added=result.added, updated=result.updated, deleted=result.deleted, items=items
    )


@router.get("/projects/{project_id}/memories", response_model=MemoryListOut)
def list_project_memories(project_id: int, session: SessionDep, user: CurrentUser) -> MemoryListOut:
    """Lists the shared project-level memories of ``project_id``."""
    project = get_accessible_project(session, project_id, user)
    return _list_out(session, MemoryScope("project", project_id=project.id))


@router.post(
    "/projects/{project_id}/memories",
    response_model=MemoryOut,
    status_code=status.HTTP_201_CREATED,
)
def create_project_memory(
    project_id: int, body: MemoryIn, request: Request, session: SessionDep, user: CurrentUser
) -> MemoryOut:
    """Adds a project-level memory entry."""
    project = get_accessible_project(session, project_id, user)
    scope = MemoryScope("project", project_id=project.id)
    return _create_in_scope(request, session, scope, body, user)


@router.get("/bots/{bot_id}/memories", response_model=MemoryListOut)
def list_bot_memories(bot_id: int, session: SessionDep, user: CurrentUser) -> MemoryListOut:
    """Lists the current user's personal DM memories with ``bot_id``."""
    scope = _bot_scope(session, bot_id, user)
    return _list_out(session, scope)


@router.post(
    "/bots/{bot_id}/memories", response_model=MemoryOut, status_code=status.HTTP_201_CREATED
)
def create_bot_memory(
    bot_id: int, body: MemoryIn, request: Request, session: SessionDep, user: CurrentUser
) -> MemoryOut:
    """Adds a personal DM memory entry for the current user and ``bot_id``."""
    scope = _bot_scope(session, bot_id, user)
    return _create_in_scope(request, session, scope, body, user)


@router.patch("/memories/{memory_id}", response_model=MemoryOut)
def patch_memory(
    memory_id: int, body: MemoryPatch, request: Request, session: SessionDep, user: CurrentUser
) -> MemoryOut:
    """Edits an accessible memory entry."""
    memory, scope = _editable_memory(session, memory_id, user)
    fields = body.model_dump(exclude_unset=True)
    try:
        update_memory(
            session,
            memory,
            title=fields.get("title"),
            content=fields.get("content"),
            category=fields.get("category"),
            source="manual",
            user_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    session.commit()
    notify_memory_updated(session, request.app.state.hub, scope)
    return memory_out(session, memory)


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_memory(memory_id: int, request: Request, session: SessionDep, user: CurrentUser) -> None:
    """Deletes an accessible memory entry."""
    memory, scope = _editable_memory(session, memory_id, user)
    delete_memory(session, memory)
    session.commit()
    notify_memory_updated(session, request.app.state.hub, scope)
