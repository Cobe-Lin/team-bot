"""Chat API: conversations, messages, attachments, interrupts and the WebSocket."""

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    status,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, exists, func, or_, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.auth.security import TokenService
from team_bot.bots.routes import avatar_url
from team_bot.bots.service import can_use_bot
from team_bot.chats import worktree
from team_bot.chats.service import (
    bot_members,
    broadcast_update,
    get_membership,
    member_user_ids,
    message_dict,
    open_dm,
    post_message,
    quote_meta,
    trim_trace,
)
from team_bot.db import utcnow
from team_bot.envvars.service import clean_group
from team_bot.models import (
    Attachment,
    Bot,
    Chat,
    ChatMember,
    EnvVar,
    Message,
    Project,
    Repo,
    User,
)
from team_bot.projects.access import get_accessible_project

router = APIRouter(prefix="/api/chats", tags=["chats"])
log = logging.getLogger(__name__)
ws_router = APIRouter(tags=["realtime"])

MAX_UPLOAD = 50 * 1024 * 1024


class ChatIn(BaseModel):
    """Creates (or reopens) a DM with a bot, or creates a project group chat."""

    kind: Literal["dm", "group"] = "dm"
    bot_id: int | None = None
    project_id: int | None = None
    title: str = Field(default="", max_length=120)
    bot_ids: list[int] = Field(default_factory=list, max_length=20)
    emails: list[str] = Field(default_factory=list, max_length=50)
    user_ids: list[int] = Field(default_factory=list, max_length=50)


class ChatPatch(BaseModel):
    """Renames a group."""

    title: str = Field(min_length=1, max_length=120)


class MemberIn(BaseModel):
    """Adds a bot (by id) or a human (by user id or email) to a group."""

    bot_id: int | None = None
    user_id: int | None = None
    email: str | None = Field(default=None, max_length=320)


class EnvGroupRef(BaseModel):
    """A project-scope env var group; groups are per owner."""

    owner_id: int
    name: str = Field(min_length=1, max_length=64)


class BindingIn(BaseModel):
    """A bot's repos and project-level env vars in this group."""

    repo_ids: list[int] = Field(default_factory=list, max_length=50)
    env_var_ids: list[int] = Field(default_factory=list, max_length=100)
    env_groups: list[EnvGroupRef] = Field(default_factory=list, max_length=50)
    worktree: bool = False


class MessageIn(BaseModel):
    """A human message.

    In groups, ``mentions`` lists the bots to wake. ``quote_id`` quotes an
    earlier message of the chat; the woken bots get its full content.
    """

    content: str = Field(default="", max_length=100_000)
    attachment_ids: list[int] = Field(default_factory=list, max_length=20)
    mentions: list[int] = Field(default_factory=list, max_length=20)
    quote_id: int | None = None


class ResetIn(BaseModel):
    """Starts a new topic for one bot, or every bot when ``bot_id`` is omitted."""

    bot_id: int | None = None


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
    env_groups: list[EnvGroupRef] = []
    worktree: bool = False
    worktree_branch: str | None = None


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
    busy: bool = False


class ChatDetail(ChatOut):
    """A chat with members and live state."""

    members: list[MemberOut]
    busy_bot_ids: list[int]
    queued_bot_ids: list[int] = []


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
        if last.kind == "recalled":
            preview = "[消息已撤回]"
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
                    env_groups=m.env_groups or [],
                    worktree=m.worktree,
                    worktree_branch=worktree.branch_name(chat.id, m.bot_id) if m.worktree else None,
                )
            )
        else:
            user = session.get(User, m.user_id)
            members.append(
                MemberOut(id=m.id, user_id=m.user_id, bot_id=None, name=user.display_name)
            )
    busy = request.app.state.runner.busy_bots(chat.id)
    return ChatDetail(
        **_summary(session, chat, membership).model_dump(exclude={"busy"}),
        members=members,
        busy=bool(busy),
        busy_bot_ids=busy,
        queued_bot_ids=request.app.state.runner.queued_bots(chat.id),
    )


@router.get("")
def list_chats(request: Request, session: SessionDep, user: CurrentUser) -> list[ChatOut]:
    """Lists the user's chats, most recently active first, with live bot activity."""
    rows = session.execute(
        select(Chat, ChatMember)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(ChatMember.user_id == user.id)
        .order_by(Chat.updated_at.desc())
    ).all()
    runner = request.app.state.runner
    out = []
    for chat, m in rows:
        item = _summary(session, chat, m)
        item.busy = bool(runner.busy_bots(chat.id))
        out.append(item)
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_chat(body: ChatIn, request: Request, session: SessionDep, user: CurrentUser):
    """Opens a DM with a bot (reusing one for the same project) or creates a group."""
    if body.kind == "group":
        return _create_group(body, request, session, user)
    bot = session.get(Bot, body.bot_id) if body.bot_id else None
    if bot is None or not can_use_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="bot_not_found")
    if body.project_id is not None:
        get_accessible_project(session, body.project_id, user)
    chat = open_dm(session, user.id, bot.id, body.project_id)
    return chat_detail(request, session, chat, get_membership(session, chat.id, user.id))


def _usable_bot(session: Session, bot_id: int, user: User) -> Bot:
    bot = session.get(Bot, bot_id)
    if bot is None or not can_use_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="bot_not_found")
    return bot


def _user_by_email(session: Session, email: str) -> User:
    found = session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if found is None or not found.is_verified:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    return found


def _user_by_id(session: Session, user_id: int) -> User:
    found = session.get(User, user_id)
    if found is None or not found.is_verified:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    return found


def _create_group(body: ChatIn, request: Request, session: Session, user: User) -> ChatDetail:
    if body.project_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="project_required")
    project = get_accessible_project(session, body.project_id, user)
    bots = [_usable_bot(session, bid, user) for bid in dict.fromkeys(body.bot_ids)]
    humans = [_user_by_email(session, e) for e in dict.fromkeys(body.emails)]
    humans += [_user_by_id(session, uid) for uid in dict.fromkeys(body.user_ids)]
    title = body.title.strip() or project.name
    chat = Chat(kind="group", title=title, project_id=project.id, created_by=user.id)
    session.add(chat)
    session.flush()
    session.add(ChatMember(chat_id=chat.id, user_id=user.id))
    for human in {h.id: h for h in humans if h.id != user.id}.values():
        session.add(ChatMember(chat_id=chat.id, user_id=human.id, added_by=user.id))
    for bot in bots:
        session.add(ChatMember(chat_id=chat.id, bot_id=bot.id, added_by=user.id))
    session.commit()
    post_message(
        session,
        request.app.state.hub,
        chat,
        kind="system",
        content=f"{user.display_name} 创建了群聊「{title}」",
    )
    return chat_detail(request, session, chat, get_membership(session, chat.id, user.id))


def _require_group(chat: Chat) -> None:
    if chat.kind != "group":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="not_a_group")


def _notify_changed(session: Session, hub, chat: Chat, extra: list[int] = ()) -> None:
    ids = sorted({*member_user_ids(session, chat.id), *extra})
    hub.publish(ids, {"type": "chat.updated", "chat_id": chat.id})


def _like_pattern(token: str) -> str:
    escaped = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped.lower()}%"


def _parse_search_bound(raw: str | None, *, end_of_day: bool = False) -> datetime | None:
    """Parses a search ``since`` / ``until`` bound (ISO 8601 or ``YYYY-MM-DD``) as UTC."""
    if raw is None or not raw.strip():
        return None
    text = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_time_range"
            ) from exc
        if end_of_day:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        return dt
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_time_range"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _chat_labels(session: Session, chat_ids: set[int]) -> dict[int, tuple[str, str]]:
    """Resolves ``chat_id -> (display_title, kind)`` for global search results."""
    if not chat_ids:
        return {}
    chats = list(session.scalars(select(Chat).where(Chat.id.in_(chat_ids))))
    labels: dict[int, tuple[str, str]] = {}
    for chat in chats:
        title = chat.title
        if chat.kind == "dm":
            bots = bot_members(session, chat.id)
            bot = session.get(Bot, bots[0].bot_id) if bots else None
            if bot:
                title = bot.name
        labels[chat.id] = (title or ("群聊" if chat.kind == "group" else "私聊"), chat.kind)
    return labels


def _run_message_search(
    *,
    session: Session,
    response: Response,
    chat_filter,
    q: str,
    since: str | None,
    until: str | None,
    before: int | None,
    limit: int,
    include_chat_info: bool,
) -> list[dict]:
    start_dt = _parse_search_bound(since, end_of_day=False)
    end_dt = _parse_search_bound(until, end_of_day=True)
    if start_dt is not None and end_dt is not None and start_dt > end_dt:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_time_range")

    tokens = [t for t in re.split(r"[\s\u2006\u200b]+", q) if t]
    if not tokens and start_dt is None and end_dt is None:
        response.headers["X-Has-More"] = "0"
        return []

    query = select(Message).where(chat_filter, Message.kind == "text")
    if start_dt is not None:
        query = query.where(Message.created_at >= start_dt)
    if end_dt is not None:
        query = query.where(Message.created_at <= end_dt)
    if before is not None:
        query = query.where(Message.id < before)
    for token in tokens:
        pat = _like_pattern(token)
        query = query.where(
            or_(
                func.lower(func.coalesce(Message.content, "")).like(pat, escape="\\"),
                exists(
                    select(1).where(
                        Attachment.message_id == Message.id,
                        func.lower(func.coalesce(Attachment.filename, "")).like(pat, escape="\\"),
                    )
                ),
            )
        )
    rows = list(session.scalars(query.order_by(Message.id.desc()).limit(limit + 1)))
    has_more = len(rows) > limit
    response.headers["X-Has-More"] = "1" if has_more else "0"
    page = rows[:limit]
    labels = _chat_labels(session, {m.chat_id for m in page}) if include_chat_info else {}
    out: list[dict] = []
    for m in page:
        item = trim_trace(message_dict(session, m))
        if include_chat_info:
            title, kind = labels.get(m.chat_id, ("", "dm"))
            item["chat_title"] = title
            item["chat_kind"] = kind
        out.append(item)
    return out


@router.get("/messages/search")
def search_all_messages(
    response: Response,
    session: SessionDep,
    user: CurrentUser,
    q: str = Query(default="", max_length=100),
    since: str | None = None,
    until: str | None = None,
    before: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    """Searches message history across every chat the caller belongs to, newest first."""
    my_chats = select(ChatMember.chat_id).where(ChatMember.user_id == user.id)
    return _run_message_search(
        session=session,
        response=response,
        chat_filter=Message.chat_id.in_(my_chats),
        q=q,
        since=since,
        until=until,
        before=before,
        limit=limit,
        include_chat_info=True,
    )


@router.patch("/{chat_id}")
def rename_chat(
    chat_id: int, body: ChatPatch, request: Request, session: SessionDep, user: CurrentUser
) -> ChatDetail:
    """Renames a group (any human member)."""
    chat, membership = get_member_chat(session, chat_id, user)
    _require_group(chat)
    chat.title = body.title.strip()
    session.commit()
    _notify_changed(session, request.app.state.hub, chat)
    return chat_detail(request, session, chat, membership)


@router.post("/{chat_id}/members", status_code=status.HTTP_201_CREATED)
def add_member(
    chat_id: int, body: MemberIn, request: Request, session: SessionDep, user: CurrentUser
) -> ChatDetail:
    """Adds a bot the user may use, or a registered human, to a group."""
    chat, membership = get_member_chat(session, chat_id, user)
    _require_group(chat)
    hub = request.app.state.hub
    if body.bot_id is not None:
        bot = _usable_bot(session, body.bot_id, user)
        exists = select(ChatMember).where(
            ChatMember.chat_id == chat.id, ChatMember.bot_id == bot.id
        )
        name = bot.name
        member = ChatMember(chat_id=chat.id, bot_id=bot.id, added_by=user.id)
    elif body.user_id is not None or body.email:
        human = (
            _user_by_id(session, body.user_id)
            if body.user_id is not None
            else _user_by_email(session, body.email or "")
        )
        exists = select(ChatMember).where(
            ChatMember.chat_id == chat.id, ChatMember.user_id == human.id
        )
        name = human.display_name
        member = ChatMember(chat_id=chat.id, user_id=human.id, added_by=user.id)
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="member_required")
    if session.scalar(exists) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="already_member")
    latest = session.scalar(select(func.max(Message.id)).where(Message.chat_id == chat.id))
    member.last_seen_message_id = latest or 0
    member.context_start = latest or 0
    session.add(member)
    session.commit()
    post_message(
        session, hub, chat, kind="system", content=f"{user.display_name} 邀请 {name} 加入了群聊"
    )
    _notify_changed(session, hub, chat)
    return chat_detail(request, session, chat, membership)


def _bot_member(session: Session, chat: Chat, member_id: int) -> ChatMember:
    member = session.get(ChatMember, member_id)
    if member is None or member.chat_id != chat.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="member_not_found")
    return member


@router.put("/{chat_id}/members/{member_id}/binding")
def bind_member(
    chat_id: int,
    member_id: int,
    body: BindingIn,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
) -> ChatDetail:
    """Sets which repos a bot works in and which project env vars it receives.

    Repos must belong to the group's project. Env vars must be project-scoped
    to this project and owned by the editor; vars someone else bound earlier
    may be kept but not added by another user.
    """
    chat, membership = get_member_chat(session, chat_id, user)
    _require_group(chat)
    member = _bot_member(session, chat, member_id)
    if member.bot_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="not_a_bot")
    repo_ids = list(dict.fromkeys(body.repo_ids))
    valid_repos = set(
        session.scalars(
            select(Repo.id).where(Repo.id.in_(repo_ids), Repo.project_id == chat.project_id)
        )
    )
    if len(valid_repos) != len(repo_ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="repo_not_found")
    env_ids = list(dict.fromkeys(body.env_var_ids))
    previous = set(member.env_var_ids or [])
    added = [i for i in env_ids if i not in previous]
    own = set(
        session.scalars(
            select(EnvVar.id).where(
                EnvVar.id.in_(added),
                EnvVar.owner_id == user.id,
                EnvVar.project_id == chat.project_id,
            )
        )
    )
    if len(own) != len(added):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="env_var_not_found")
    groups = _env_groups(session, chat, member, body.env_groups, user)
    if body.worktree and not repo_ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="worktree_needs_repo")
    changing = body.worktree or member.worktree
    if changing and member.bot_id in request.app.state.runner.busy_bots(chat.id):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="bot_busy")
    _sync_worktrees(request, session, chat, member, repo_ids if body.worktree else [])
    member.repo_ids = repo_ids
    member.env_var_ids = env_ids
    member.env_groups = groups
    member.worktree = body.worktree
    session.commit()
    _notify_changed(session, request.app.state.hub, chat)
    return chat_detail(request, session, chat, membership)


def _env_groups(
    session: Session, chat: Chat, member: ChatMember, refs: list[EnvGroupRef], user: User
) -> list[dict]:
    """Validates a member's group bindings the way single variables are.

    Only the editor's own project-scope groups may be added; groups someone
    else bound earlier may be kept.
    """
    previous = {(g["owner_id"], g["name"]) for g in member.env_groups or []}
    wanted = list(dict.fromkeys((r.owner_id, clean_group(r.name)) for r in refs))
    added = [name for owner, name in wanted if (owner, name) not in previous]
    if any(owner != user.id for owner, name in wanted if (owner, name) not in previous):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="env_group_not_found")
    known = set(
        session.scalars(
            select(EnvVar.group_name).where(
                EnvVar.owner_id == user.id,
                EnvVar.project_id == chat.project_id,
                EnvVar.group_name.in_(added),
            )
        )
    )
    if set(added) - known:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="env_group_not_found")
    return [{"owner_id": owner, "name": name} for owner, name in wanted]


def _member_repos(session: Session, chat: Chat, ids: list[int]) -> list[Repo]:
    if not ids:
        return []
    query = select(Repo).where(Repo.id.in_(ids), Repo.project_id == chat.project_id)
    return sorted(session.scalars(query), key=lambda r: ids.index(r.id))


def _sync_worktrees(
    request: Request, session: Session, chat: Chat, member: ChatMember, wanted: list[int]
) -> None:
    """Creates the bot's worktrees for ``wanted`` and removes those no longer bound.

    Raises:
        HTTPException: A repo cannot host a worktree, or a worktree to remove
            still has uncommitted changes (``worktree_dirty``).
    """
    home = request.app.state.settings.home
    try:
        worktree.ensure(home, chat.id, member.bot_id, _member_repos(session, chat, wanted))
    except worktree.WorktreeError as exc:
        log.warning("worktree for chat %s bot %s: %s", chat.id, member.bot_id, exc)
        raise HTTPException(status.HTTP_409_CONFLICT, detail=exc.code) from exc
    old = member.repo_ids if member.worktree else []
    dropped = [i for i in old or [] if i not in wanted]
    if dropped and worktree.remove(
        home, chat.id, member.bot_id, _member_repos(session, chat, dropped)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="worktree_dirty")


def _drop_worktrees(request: Request, session: Session, chat: Chat, member: ChatMember) -> None:
    """Removes a leaving bot's clean worktrees; ones with changes stay on disk."""
    if member.bot_id and member.worktree:
        repos = _member_repos(session, chat, member.repo_ids or [])
        try:
            worktree.remove(request.app.state.settings.home, chat.id, member.bot_id, repos)
        except worktree.WorktreeError:
            log.exception("removing worktrees of chat %s bot %s", chat.id, member.bot_id)


@router.delete("/{chat_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    chat_id: int, member_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> None:
    """Removes a member: yourself, a bot you added, or anyone if you created the group."""
    chat, membership = get_member_chat(session, chat_id, user)
    _require_group(chat)
    member = _bot_member(session, chat, member_id)
    allowed = member.id == membership.id or chat.created_by == user.id or member.added_by == user.id
    if not allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    hub = request.app.state.hub
    if member.bot_id:
        request.app.state.runner.interrupt(chat.id, member.bot_id)
        name = session.get(Bot, member.bot_id).name
    else:
        name = session.get(User, member.user_id).display_name
    removed_user = member.user_id
    leaving = member.id == membership.id
    _drop_worktrees(request, session, chat, member)
    session.delete(member)
    session.commit()
    if removed_user is not None:
        hub.publish([removed_user], {"type": "chat.removed", "chat_id": chat.id})
    text = f"{name} 退出了群聊" if leaving else f"{user.display_name} 将 {name} 移出了群聊"
    post_message(session, hub, chat, kind="system", content=text)
    _notify_changed(session, hub, chat)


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
    for member in session.scalars(select(ChatMember).where(ChatMember.chat_id == chat.id)):
        _drop_worktrees(request, session, chat, member)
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
    return [trim_trace(message_dict(session, m)) for m in reversed(rows)]


@router.get("/{chat_id}/messages/search")
def search_messages(
    chat_id: int,
    response: Response,
    session: SessionDep,
    user: CurrentUser,
    q: str = Query(default="", max_length=100),
    since: str | None = None,
    until: str | None = None,
    before: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    """Searches one chat's history by keyword(s) and/or time range, newest first."""
    get_member_chat(session, chat_id, user)
    return _run_message_search(
        session=session,
        response=response,
        chat_filter=Message.chat_id == chat_id,
        q=q,
        since=since,
        until=until,
        before=before,
        limit=limit,
        include_chat_info=False,
    )


@router.get("/{chat_id}/messages/{message_id}")
def get_message(chat_id: int, message_id: int, session: SessionDep, user: CurrentUser) -> dict:
    """Returns one message in full, including the process left out of pages."""
    get_member_chat(session, chat_id, user)
    msg = session.get(Message, message_id)
    if msg is None or msg.chat_id != chat_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="message_not_found")
    return message_dict(session, msg)


RECALL_WINDOW = timedelta(hours=24)
"""How long after sending a user may still recall a message."""

RECALLED_EXCERPT = "该消息已撤回"


@router.post("/{chat_id}/messages/{message_id}/recall")
def recall_message(
    chat_id: int, message_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Recalls the caller's own message: its text and files are removed for everyone.

    The message stays in place as a ``recalled`` marker so the timeline keeps
    its shape; bots never get it again, quotes of it are blanked and its
    attachments are deleted from disk. Bots that already read it keep what
    they read.

    Raises:
        HTTPException: 404 if the message is not in the chat; 403 if it is not
            the caller's; 409 if it is no longer a text message or is older
            than ``RECALL_WINDOW``.
    """
    chat, _ = get_member_chat(session, chat_id, user)
    msg = session.get(Message, message_id)
    if msg is None or msg.chat_id != chat.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="message_not_found")
    if msg.user_id != user.id or msg.bot_id is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_your_message")
    if msg.kind != "text":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="not_recallable")
    if utcnow() - msg.created_at > RECALL_WINDOW:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="recall_expired")
    for att in session.scalars(select(Attachment).where(Attachment.message_id == msg.id)):
        Path(att.path).unlink(missing_ok=True)
        session.delete(att)
    msg.kind = "recalled"
    msg.content = ""
    msg.meta = {"recalled_at": utcnow().isoformat()}
    hub = request.app.state.hub
    quoting = session.scalars(
        select(Message).where(
            Message.chat_id == chat.id,
            Message.id > msg.id,
            cast(Message.meta, String).like(f'%"id": {msg.id}%'),
        )
    )
    changed = []
    for other in quoting:
        quote = (other.meta or {}).get("quote")
        if quote and quote.get("id") == msg.id:
            other.meta = {**other.meta, "quote": {**quote, "excerpt": RECALLED_EXCERPT}}
            changed.append(other)
    session.commit()
    for m in [msg, *changed]:
        broadcast_update(session, hub, m)
    return message_dict(session, msg)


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
    meta: dict = {}
    if body.quote_id is not None:
        quoted = session.get(Message, body.quote_id)
        if quoted is None or quoted.chat_id != chat.id or quoted.kind != "text":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="bad_quote")
        if quoted.status == "streaming":
            raise HTTPException(status.HTTP_409_CONFLICT, detail="quote_streaming")
        meta["quote"] = quote_meta(session, quoted)
    targets = wake_targets(session, chat, body.mentions, body.content)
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
        request.app.state.runner.submit(chat.id, bot_id, user.id)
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
    download: bool = False,
) -> FileResponse:
    """Serves an attachment; accepts ``?token=`` so links work in ``<a>``/``<img>``.

    Images, video, audio and PDFs open in the browser unless ``download`` is
    set; anything else (HTML, SVG, scripts) is always a download so it
    cannot run in the app's origin.
    """
    header = request.headers.get("authorization", "")
    raw = header.removeprefix("Bearer ").strip() or token
    user = user_from_token(session, request.app.state.tokens, raw)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")
    get_member_chat(session, chat_id, user)
    att = session.get(Attachment, attachment_id)
    if att is None or att.chat_id != chat_id or not Path(att.path).is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="attachment_not_found")
    inline = not download and viewable(att.content_type)
    return FileResponse(
        att.path,
        media_type=att.content_type,
        filename=att.filename,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


def viewable(content_type: str) -> bool:
    """Whether a type is safe to display in the app's origin."""
    kind = content_type.split(";")[0].strip().lower()
    if kind == "image/svg+xml":
        return False
    return kind.startswith(("image/", "video/", "audio/")) or kind == "application/pdf"


def reveal_in_file_manager(path: Path) -> None:
    """Opens the server's file manager with ``path`` selected (its folder on Linux).

    Raises:
        RuntimeError: If the manager command is missing or fails.
    """
    import subprocess
    import sys

    if sys.platform == "darwin":
        command = ["open", "-R", str(path)]
    elif sys.platform == "win32":
        command = ["explorer", f"/select,{path}"]
    else:
        command = ["xdg-open", str(path.parent)]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=5)
    except FileNotFoundError as exc:
        raise RuntimeError("服务器上没有可用的文件管理器命令") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("打开文件管理器超时") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip() if exc.stderr else ""
        raise RuntimeError(detail or "文件管理器返回了错误") from exc


@router.post("/{chat_id}/attachments/{attachment_id}/reveal")
def reveal_attachment(
    chat_id: int, attachment_id: int, session: SessionDep, user: CurrentUser
) -> dict:
    """Reveals one of the chat's attachments in the server's file manager.

    Useful on self-hosted installs where the server runs on the machine in
    front of you; on a remote server the folder opens there, not for you.
    """
    get_member_chat(session, chat_id, user)
    att = session.get(Attachment, attachment_id)
    if att is None or att.chat_id != chat_id or not Path(att.path).is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="attachment_not_found")
    try:
        reveal_in_file_manager(Path(att.path))
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}


@router.post("/{chat_id}/interrupt", status_code=status.HTTP_204_NO_CONTENT)
def interrupt(
    chat_id: int, body: InterruptIn, request: Request, session: SessionDep, user: CurrentUser
) -> None:
    """Stops bot turns in the chat for the caller.

    The running turn stops and the caller's own queued requests are dropped;
    requests other members queued meanwhile still get answered.
    """
    get_member_chat(session, chat_id, user)
    upto = session.scalar(select(func.max(Message.id)).where(Message.chat_id == chat_id)) or 0
    request.app.state.runner.interrupt(chat_id, body.bot_id, by_user=user.id, upto=upto)


@router.post("/{chat_id}/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset_context(
    chat_id: int, body: ResetIn, request: Request, session: SessionDep, user: CurrentUser
) -> None:
    """Starts a new topic: bots forget the conversation so far.

    Drops their native sessions and marks where the new topic begins, so the
    earlier messages are not handed over again on an engine switch either.
    Refused while a target bot is replying, since that run would write its
    session back.
    """
    chat, _ = get_member_chat(session, chat_id, user)
    members = [m for m in bot_members(session, chat.id) if body.bot_id in (None, m.bot_id)]
    if not members:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="member_not_found")
    busy = set(request.app.state.runner.busy_bots(chat.id))
    if any(m.bot_id in busy for m in members):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="bot_busy")
    meta: dict = {"reset": True}
    if len(members) == 1 and chat.kind == "group":
        text = f"{user.display_name} 为 {session.get(Bot, members[0].bot_id).name} 开启了新话题"
        meta["bot_id"] = members[0].bot_id
    else:
        text = f"{user.display_name} 开启了新话题，bot 不再记得之前的内容"
    hub = request.app.state.hub
    note = post_message(session, hub, chat, kind="system", content=text, meta=meta)
    for m in members:
        m.pending_ids = []
        m.driver_session = None
        m.driver_key = None
        m.driver_prompt = None
        m.memory_digest = None
        m.context_start = note.id
        m.last_seen_message_id = max(m.last_seen_message_id, note.id)
    session.commit()
    if extractor := getattr(request.app.state, "memory_extractor", None):
        extractor.schedule(chat.id, immediate=True)


@router.post("/{chat_id}/compact", status_code=status.HTTP_202_ACCEPTED)
def compact_context(
    chat_id: int, body: ResetIn, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Has one bot (or every bot) sum up its conversation and continue from that.

    Each bot keeps its own context, so each writes its own summary; bots that
    have not replied in the current topic have nothing to compact and are
    skipped. Refused while a target bot is replying.
    """
    chat, _ = get_member_chat(session, chat_id, user)
    members = [m for m in bot_members(session, chat.id) if body.bot_id in (None, m.bot_id)]
    if not members:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="member_not_found")
    runner = request.app.state.runner
    busy = set(runner.busy_bots(chat.id))
    if any(m.bot_id in busy for m in members):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="bot_busy")
    targets = [
        m.bot_id
        for m in members
        if session.scalar(
            select(Message.id)
            .where(
                Message.chat_id == chat.id,
                Message.bot_id == m.bot_id,
                Message.id > m.context_start,
                Message.kind == "text",
            )
            .limit(1)
        )
    ]
    if not targets:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="nothing_to_compact")
    for bot_id in targets:
        runner.compact(chat.id, bot_id, user.id)
    return {"bot_ids": targets}


@router.post("/{chat_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(chat_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Marks the chat read up to the first reply that is still being written.

    A reply that finishes after the user left must still count as unread.
    """
    _, membership = get_member_chat(session, chat_id, user)
    open_reply = session.scalar(
        select(func.min(Message.id)).where(
            Message.chat_id == chat_id,
            Message.status == "streaming",
            Message.user_id.is_distinct_from(user.id),
        )
    )
    latest = session.scalar(select(func.max(Message.id)).where(Message.chat_id == chat_id))
    seen = open_reply - 1 if open_reply else latest or 0
    membership.last_seen_message_id = max(membership.last_seen_message_id, seen)
    session.commit()


@ws_router.websocket("/api/ws")
async def realtime(ws: WebSocket, token: str | None = None) -> None:
    """Streams realtime events (messages, deltas, bot status, cards) to the user."""
    state = ws.app.state
    with state.session_factory() as session:
        user = user_from_token(session, state.tokens, token)
        user_id = user.id if user else None
    # Accept before closing with 4401: closing prior to accept makes Uvicorn
    # reject the HTTP handshake with 403, which browsers surface only as 1006
    # and never match the client's 4401 token-refresh handler.
    await ws.accept()
    if user_id is None:
        await ws.close(code=4401)
        return
    await state.hub.serve(user_id, ws)
