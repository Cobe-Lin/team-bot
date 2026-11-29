"""Share links: a chat member picks messages and gets a read-only link.

The shared page shows only the chosen messages' text and attachments, never
the bots' process (tools, reasoning) or quoted messages that were not chosen.
Links are visible to signed-in users by default; the creator can make one
public, and can turn it off at any time.
"""

import secrets
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.chats.routes import get_member_chat, user_from_token, viewable
from team_bot.chats.service import sender_name
from team_bot.db import utcnow
from team_bot.models import Attachment, Chat, Message, Share, User

router = APIRouter(tags=["shares"])

_bearer = HTTPBearer(auto_error=False)

MAX_MESSAGES = 200
"""Messages one link may hold."""

SHAREABLE_STATUS = ("done", "error", "interrupted")
"""Message states that can be shared; replies still being written cannot."""


class ShareIn(BaseModel):
    """Creates a link to some of a chat's messages."""

    message_ids: list[int] = Field(min_length=1, max_length=MAX_MESSAGES)
    title: str = Field(default="", max_length=120)
    visibility: Literal["login", "public"] = "login"


class ShareOut(BaseModel):
    """A created link."""

    token: str
    path: str
    title: str
    visibility: str
    message_count: int
    created_at: datetime


class SharedAttachment(BaseModel):
    """An attachment of a shared message."""

    id: int
    filename: str
    size: int = 0
    content_type: str = "application/octet-stream"


class SharedMessage(BaseModel):
    """A shared message, without the bot's process or other metadata."""

    id: int
    sender_name: str
    sender_kind: Literal["user", "bot", "system"]
    content: str
    status: str
    created_at: datetime
    attachments: list[SharedAttachment]


class SharedView(BaseModel):
    """What the shared page shows."""

    token: str
    title: str
    chat_title: str
    visibility: str
    creator_name: str
    is_creator: bool
    created_at: datetime
    messages: list[SharedMessage]


def optional_user(
    request: Request,
    session: SessionDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User | None:
    """Returns the signed-in user, or ``None`` for anonymous visitors."""
    raw = creds.credentials if creds else None
    return user_from_token(session, request.app.state.tokens, raw)


MaybeUser = Annotated[User | None, Depends(optional_user)]


def _attachments(msg: Message) -> list[dict]:
    return [a for a in (msg.meta or {}).get("attachments", []) if "id" in a]


def _default_title(chat: Chat, count: int) -> str:
    name = chat.title or ("群聊" if chat.kind == "group" else "对话")
    return f"{name} 的 {count} 条消息"


@router.post(
    "/api/chats/{chat_id}/shares", status_code=status.HTTP_201_CREATED, response_model=ShareOut
)
def create_share(chat_id: int, body: ShareIn, session: SessionDep, user: CurrentUser) -> ShareOut:
    """Creates a link to the chosen messages of a chat the user belongs to.

    Raises:
        HTTPException: 404 if the chat is not the user's; 422 if a message is
            not a finished text message of this chat.
    """
    chat, _ = get_member_chat(session, chat_id, user)
    ids = list(dict.fromkeys(body.message_ids))
    rows = list(
        session.scalars(
            select(Message)
            .where(Message.id.in_(ids), Message.chat_id == chat.id)
            .order_by(Message.id)
        )
    )
    if len(rows) != len(ids) or any(
        m.kind != "text" or m.status not in SHAREABLE_STATUS for m in rows
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="message_not_shareable")
    share = Share(
        token=secrets.token_urlsafe(24),
        chat_id=chat.id,
        creator_id=user.id,
        title=body.title.strip() or _default_title(chat, len(rows)),
        message_ids=[m.id for m in rows],
        visibility=body.visibility,
    )
    session.add(share)
    session.commit()
    return _share_out(share)


def _share_out(share: Share) -> ShareOut:
    return ShareOut(
        token=share.token,
        path=f"/s/{share.token}",
        title=share.title,
        visibility=share.visibility,
        message_count=len(share.message_ids),
        created_at=share.created_at,
    )


def _load(session: Session, token: str, user: User | None) -> Share:
    """Loads a live share the visitor may see.

    Raises:
        HTTPException: 404 if missing or revoked; 401 if it needs a login.
    """
    share = session.scalar(select(Share).where(Share.token == token))
    if share is None or share.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="share_not_found")
    if share.visibility != "public" and user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="login_required")
    return share


def _sender_kind(msg: Message) -> Literal["user", "bot", "system"]:
    if msg.bot_id:
        return "bot"
    return "user" if msg.user_id else "system"


@router.get("/api/shares/{token}", response_model=SharedView)
def view_share(token: str, session: SessionDep, user: MaybeUser) -> SharedView:
    """Returns a shared selection of messages."""
    share = _load(session, token, user)
    chat = session.get(Chat, share.chat_id)
    rows = session.scalars(
        select(Message)
        .where(
            Message.id.in_(share.message_ids),
            Message.chat_id == share.chat_id,
            Message.kind != "recalled",
        )
        .order_by(Message.id)
    )
    creator = session.get(User, share.creator_id) if share.creator_id else None
    return SharedView(
        token=share.token,
        title=share.title,
        chat_title=chat.title if chat else "",
        visibility=share.visibility,
        creator_name=creator.display_name if creator else "已删除的用户",
        is_creator=user is not None and user.id == share.creator_id,
        created_at=share.created_at,
        messages=[
            SharedMessage(
                id=m.id,
                sender_name=sender_name(session, m),
                sender_kind=_sender_kind(m),
                content=m.content,
                status=m.status,
                created_at=m.created_at,
                attachments=[SharedAttachment(**a) for a in _attachments(m)],
            )
            for m in rows
        ],
    )


@router.get("/api/shares/{token}/attachments/{attachment_id}")
def share_attachment(
    token: str,
    attachment_id: int,
    request: Request,
    session: SessionDep,
    access: str | None = None,
    download: bool = False,
) -> FileResponse:
    """Serves an attachment of a shared message.

    Signed-in visitors of a login-only link pass their token as ``?access=``
    so the URL works in ``<img>`` and ``<a>``. Same inline rules as chat
    attachments: only images, media and PDFs are shown in the browser.
    """
    header = request.headers.get("authorization", "")
    raw = header.removeprefix("Bearer ").strip() or access
    user = user_from_token(session, request.app.state.tokens, raw)
    share = _load(session, token, user)
    att = session.get(Attachment, attachment_id)
    shared = (
        att is not None and att.chat_id == share.chat_id and att.message_id in share.message_ids
    )
    if shared:
        msg = session.get(Message, att.message_id)
        shared = msg is not None and any(a["id"] == att.id for a in _attachments(msg))
    if not shared or not Path(att.path).is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="attachment_not_found")
    inline = not download and viewable(att.content_type)
    return FileResponse(
        att.path,
        media_type=att.content_type,
        filename=att.filename,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/chats/{chat_id}/shares", response_model=list[ShareOut])
def list_shares(chat_id: int, session: SessionDep, user: CurrentUser) -> list[ShareOut]:
    """Lists the live links the user created in a chat, newest first."""
    get_member_chat(session, chat_id, user)
    rows = session.scalars(
        select(Share)
        .where(Share.chat_id == chat_id, Share.creator_id == user.id, Share.revoked_at.is_(None))
        .order_by(Share.id.desc())
    )
    return [_share_out(s) for s in rows]


@router.delete("/api/shares/{token}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_share(token: str, session: SessionDep, user: CurrentUser) -> None:
    """Turns a link off. Only its creator (or an admin) may do this."""
    share = session.scalar(select(Share).where(Share.token == token))
    if share is None or share.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="share_not_found")
    if share.creator_id != user.id and not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_share_creator")
    share.revoked_at = utcnow()
    session.commit()
