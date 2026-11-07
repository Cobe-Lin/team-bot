"""Chat API: conversations, messages, attachments, interrupts and the WebSocket."""

import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    status,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.auth.security import TokenService
from team_bot.bots.routes import avatar_url
from team_bot.bots.service import can_use_bot
from team_bot.chats.service import (
    bot_members,
    get_membership,
    message_dict,
    post_message,
)
from team_bot.models import Attachment, Bot, Chat, ChatMember, Message, Project, User
from team_bot.projects.access import get_accessible_project

router = APIRouter(prefix="/api/chats", tags=["chats"])
ws_router = APIRouter(tags=["realtime"])

MAX_UPLOAD = 50 * 1024 * 1024


class ChatIn(BaseModel):
    """Creates (or reopens) a DM with a bot."""

    kind: Literal["dm"] = "dm"
    bot_id: int
    project_id: int | None = None


class MessageIn(BaseModel):
    """A human message. In groups, ``mentions`` lists the bots to wake."""

    content: str = Field(default="", max_length=100_000)
    attachment_ids: list[int] = Field(default_factory=list, max_length=20)
    mentions: list[int] = Field(default_factory=list, max_length=20)


class InterruptIn(BaseModel):
    """Stops one bot, or every bot when ``bot_id`` is omitted."""

    bot_id: int | None = None


class MemberOut(BaseModel):
    """A chat member."""

    id: int
    user_id: int | None
    bot_id: int | None
    name: str
    avatar_url: str | None = None
    harness: str | None = None
    added_by: int | None = None
    repo_ids: list[int] = []
    env_var_ids: list[int] = []


class ChatOut(BaseModel):
    """A chat with its list-view summary."""

    id: int
    kind: str
    title: str
    project_id: int | None
    project_name: str | None = None
    created_by: int | None
    updated_at: datetime
    avatar_url: str | None = None
    last_message: str = ""
    unread: int = 0


class ChatDetail(ChatOut):
    """A chat with members and live state."""

    members: list[MemberOut]
    busy_bot_ids: list[int]


def user_from_token(session: Session, tokens: TokenService, token: str | None) -> User | None:
    """Resolves a verified user from a raw access token (WebSocket, downloads)."""
    claims = tokens.verify(token, "access") if token else None
    user = session.get(User, claims.user_id) if claims else None
    if user is None or claims.version != user.token_version or not user.is_verified:
        return None
    return user


def get_member_chat(session: Session, chat_id: int, user: User) -> tuple[Chat, ChatMember]:
    """Loads a chat the user belongs to.

    Raises:
        HTTPException: 404 if missing or the user is not a member.
    """
    chat = session.get(Chat, chat_id)
    membership = get_membership(session, chat_id, user.id) if chat else None
    if chat is None or membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="chat_not_found")
    return chat, membership


def _summary(session: Session, chat: Chat, membership: ChatMember) -> ChatOut:
    title, avatar = chat.title, None
    if chat.kind == "dm":
        bots = bot_members(session, chat.id)
        bot = session.get(Bot, bots[0].bot_id) if bots else None
        if bot:
            title, avatar = bot.name, avatar_url(bot)
    last = session.scalar(
        select(Message).where(Message.chat_id == chat.id).order_by(Message.id.desc()).limit(1)
    )
    unread = session.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.chat_id == chat.id,
            Message.id > membership.last_seen_message_id,
            Message.user_id.is_distinct_from(membership.user_id),
        )
    )
    project = session.get(Project, chat.project_id) if chat.project_id else None
    preview = ""
    if last:
        preview = last.content.strip().splitlines()[0][:80] if last.content.strip() else ""
        if not preview and last.meta.get("attachments"):
            preview = "[附件]"
    return ChatOut(
        id=chat.id,
        kind=chat.kind,
        title=title,
        project_id=chat.project_id,
        project_name=project.name if project else None,
        created_by=chat.created_by,
        updated_at=chat.updated_at,
        avatar_url=avatar,
        last_message=preview,
        unread=unread or 0,
    )


def chat_detail(request: Request, session: Session, chat: Chat, membership: ChatMember):
    """Builds the full chat view."""
    members = []
    for m in session.scalars(select(ChatMember).where(ChatMember.chat_id == chat.id)):
        if m.bot_id:
            bot = session.get(Bot, m.bot_id)
            members.append(
                MemberOut(
                    id=m.id,
                    user_id=None,
                    bot_id=m.bot_id,
                    name=bot.name,
                    avatar_url=avatar_url(bot),
                    harness=bot.harness,
                    added_by=m.added_by,
                    repo_ids=m.repo_ids or [],
                    env_var_ids=m.env_var_ids or [],
                )
            )
        else:
            user = session.get(User, m.user_id)
            members.append(
                MemberOut(id=m.id, user_id=m.user_id, bot_id=None, name=user.display_name)
            )
    return ChatDetail(
        **_summary(session, chat, membership).model_dump(),
        members=members,
        busy_bot_ids=request.app.state.runner.busy_bots(chat.id),
    )


@router.get("")
def list_chats(session: SessionDep, user: CurrentUser) -> list[ChatOut]:
    """Lists the user's chats, most recently active first."""
    rows = session.execute(
        select(Chat, ChatMember)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(ChatMember.user_id == user.id)
        .order_by(Chat.updated_at.desc())
    ).all()
    return [_summary(session, chat, m) for chat, m in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_chat(body: ChatIn, request: Request, session: SessionDep, user: CurrentUser):
    """Opens a DM with a bot, reusing an existing one for the same project."""
    bot = session.get(Bot, body.bot_id)
    if bot is None or not can_use_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="bot_not_found")
    if body.project_id is not None:
        get_accessible_project(session, body.project_id, user)
    mine = select(ChatMember.chat_id).where(ChatMember.user_id == user.id)
    existing = session.scalar(
        select(Chat)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(
            Chat.kind == "dm",
            Chat.id.in_(mine),
            ChatMember.bot_id == bot.id,
            Chat.project_id.is_(None)
            if body.project_id is None
            else Chat.project_id == body.project_id,
        )
    )
    chat = existing
    if chat is None:
        chat = Chat(kind="dm", title="", project_id=body.project_id, created_by=user.id)
        session.add(chat)
        session.flush()
        session.add_all(
            [
                ChatMember(chat_id=chat.id, user_id=user.id),
                ChatMember(chat_id=chat.id, bot_id=bot.id, added_by=user.id),
            ]
        )
        session.commit()
    return chat_detail(request, session, chat, get_membership(session, chat.id, user.id))


@router.get("/{chat_id}")
def get_chat(chat_id: int, request: Request, session: SessionDep, user: CurrentUser) -> ChatDetail:
    """Returns a chat with members."""
    chat, membership = get_member_chat(session, chat_id, user)
    return chat_detail(request, session, chat, membership)


@router.delete("/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_chat(chat_id: int, request: Request, session: SessionDep, user: CurrentUser) -> None:
    """Deletes a DM (any member) or a group (its creator)."""
    chat, _ = get_member_chat(session, chat_id, user)
    if chat.kind == "group" and chat.created_by != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    request.app.state.runner.interrupt(chat.id)
    session.delete(chat)
    session.commit()


@router.get("/{chat_id}/messages")
def list_messages(
    chat_id: int,
    session: SessionDep,
    user: CurrentUser,
    before: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    """Returns up to ``limit`` messages older than ``before``, oldest first."""
    get_member_chat(session, chat_id, user)
    query = select(Message).where(Message.chat_id == chat_id)
    if before:
        query = query.where(Message.id < before)
    rows = list(session.scalars(query.order_by(Message.id.desc()).limit(limit)))
    return [message_dict(session, m) for m in reversed(rows)]


def wake_targets(session: Session, chat: Chat, mentions: list[int], content: str) -> list[int]:
    """Bots a human message should wake: the DM's bot, or mentioned group bots."""
    bots = {m.bot_id: session.get(Bot, m.bot_id) for m in bot_members(session, chat.id)}
    if chat.kind == "dm":
        return list(bots)
    named = {
        bid
        for bid, bot in bots.items()
        if bot and re.search(rf"@{re.escape(bot.name)}(?![\w-])", content)
    }
    if re.search(r"@(所有人|all)(?![\w-])", content):
        named = set(bots)
    return sorted(named | {b for b in mentions if b in bots})


@router.post("/{chat_id}/messages", status_code=status.HTTP_201_CREATED)
def send_message(
    chat_id: int, body: MessageIn, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Posts a message and wakes the targeted bots."""
    chat, membership = get_member_chat(session, chat_id, user)
    attachments = list(
        session.scalars(
            select(Attachment).where(
                Attachment.id.in_(body.attachment_ids),
                Attachment.chat_id == chat.id,
                Attachment.uploader_id == user.id,
                Attachment.message_id.is_(None),
            )
        )
    )
    if not body.content.strip() and not attachments:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="empty_message")
    targets = wake_targets(session, chat, body.mentions, body.content)
    meta: dict = {}
    if attachments:
        meta["attachments"] = [
            {"id": a.id, "filename": a.filename, "size": a.size, "content_type": a.content_type}
            for a in attachments
        ]
    if targets and chat.kind == "group":
        meta["mentions"] = targets
    msg = post_message(
        session, request.app.state.hub, chat, user_id=user.id, content=body.content, meta=meta
    )
    for att in attachments:
        att.message_id = msg.id
    membership.last_seen_message_id = msg.id
    session.commit()
    for bot_id in targets:
        request.app.state.runner.submit(chat.id, bot_id)
    return message_dict(session, msg)


@router.post("/{chat_id}/attachments", status_code=status.HTTP_201_CREATED)
async def upload_attachment(
    chat_id: int, file: UploadFile, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Stores an upload for a message about to be sent."""
    get_member_chat(session, chat_id, user)
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="file_too_large")
    name = Path(file.filename or "file").name[:200] or "file"
    folder = request.app.state.settings.home / "uploads" / f"chat-{chat_id}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex[:12]}-{name}"
    path.write_bytes(data)
    att = Attachment(
        chat_id=chat_id,
        uploader_id=user.id,
        filename=name,
        path=str(path),
        size=len(data),
        content_type=file.content_type or "application/octet-stream",
    )
    session.add(att)
    session.commit()
    return {"id": att.id, "filename": att.filename, "size": att.size}


@router.get("/{chat_id}/attachments/{attachment_id}")
def download_attachment(
    chat_id: int,
    attachment_id: int,
    request: Request,
    session: SessionDep,
    token: str | None = None,
) -> FileResponse:
    """Downloads an attachment; accepts ``?token=`` so links work in ``<a>``/``<img>``."""
    header = request.headers.get("authorization", "")
    raw = header.removeprefix("Bearer ").strip() or token
    user = user_from_token(session, request.app.state.tokens, raw)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")
    get_member_chat(session, chat_id, user)
    att = session.get(Attachment, attachment_id)
    if att is None or att.chat_id != chat_id or not Path(att.path).is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="attachment_not_found")
    return FileResponse(att.path, media_type=att.content_type, filename=att.filename)


@router.post("/{chat_id}/interrupt", status_code=status.HTTP_204_NO_CONTENT)
def interrupt(
    chat_id: int, body: InterruptIn, request: Request, session: SessionDep, user: CurrentUser
) -> None:
    """Stops running bot turns in the chat."""
    get_member_chat(session, chat_id, user)
    request.app.state.runner.interrupt(chat_id, body.bot_id)


@router.post("/{chat_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(chat_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Marks every message in the chat as read."""
    _, membership = get_member_chat(session, chat_id, user)
    latest = session.scalar(select(func.max(Message.id)).where(Message.chat_id == chat_id))
    membership.last_seen_message_id = latest or 0
    session.commit()


@ws_router.websocket("/api/ws")
async def realtime(ws: WebSocket, token: str | None = None) -> None:
    """Streams realtime events (messages, deltas, bot status, cards) to the user."""
    state = ws.app.state
    with state.session_factory() as session:
        user = user_from_token(session, state.tokens, token)
        user_id = user.id if user else None
    if user_id is None:
        await ws.close(code=4401)
        return
    await ws.accept()
    await state.hub.serve(user_id, ws)
