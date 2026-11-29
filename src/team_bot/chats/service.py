"""Chat queries and serialization shared by routes and the runner."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Bot, Chat, ChatMember, Message, User


def member_user_ids(session: Session, chat_id: int) -> list[int]:
    """Returns the ids of human members."""
    return list(
        session.scalars(
            select(ChatMember.user_id).where(
                ChatMember.chat_id == chat_id, ChatMember.user_id.is_not(None)
            )
        )
    )


def bot_members(session: Session, chat_id: int) -> list[ChatMember]:
    """Returns the bot members of a chat."""
    return list(
        session.scalars(
            select(ChatMember).where(ChatMember.chat_id == chat_id, ChatMember.bot_id.is_not(None))
        )
    )


def get_membership(session: Session, chat_id: int, user_id: int) -> ChatMember | None:
    """Returns the user's membership row, if any."""
    return session.scalar(
        select(ChatMember).where(ChatMember.chat_id == chat_id, ChatMember.user_id == user_id)
    )


def sender_name(session: Session, msg: Message) -> str:
    """Display name of a message's sender."""
    if msg.bot_id:
        bot = session.get(Bot, msg.bot_id)
        return bot.name if bot else "已删除的 Bot"
    if msg.user_id:
        user = session.get(User, msg.user_id)
        return user.display_name if user else "已删除的用户"
    return "系统"


def message_dict(session: Session, msg: Message) -> dict:
    """Serializes a message for the API and WebSocket."""
    return {
        "id": msg.id,
        "chat_id": msg.chat_id,
        "user_id": msg.user_id,
        "bot_id": msg.bot_id,
        "sender_name": sender_name(session, msg),
        "kind": msg.kind,
        "content": msg.content,
        "meta": msg.meta or {},
        "status": msg.status,
        "created_at": msg.created_at,
    }


THINKING_PREVIEW = 300
"""Characters of reasoning kept on a message in history pages."""


def trim_trace(data: dict) -> dict:
    """Drops the bulky parts of a finished reply's process for history pages.

    Tool outputs and long reasoning make up most of a page's bytes yet are
    only seen when the process is expanded, so they are left out and marked
    with ``meta.trimmed``; the client fetches the full message on demand.
    Replies still streaming are returned as they are.
    """
    meta = data["meta"]
    if data["status"] == "streaming" or not (meta.get("tools") or meta.get("thinking")):
        return data
    thinking = meta.get("thinking") or ""
    tools = meta.get("tools") or []
    if len(thinking) <= THINKING_PREVIEW and not any(t.get("output") for t in tools):
        return data
    slim = dict(meta, trimmed=True)
    if thinking:
        slim["thinking"] = thinking[:THINKING_PREVIEW]
    slim["tools"] = [
        {k: v for k, v in t.items() if k != "output"}
        | ({"has_output": True} if t.get("output") else {})
        for t in tools
    ]
    return dict(data, meta=slim)


QUOTE_EXCERPT = 200
"""Characters of a quoted message shown in the quoting bubble."""


def quote_meta(session: Session, quoted: Message) -> dict:
    """Summarizes a quoted message for the quoting message's ``meta``."""
    text = " ".join(quoted.content.split())
    if not text and (quoted.meta or {}).get("attachments"):
        text = "[附件] " + "、".join(a["filename"] for a in quoted.meta["attachments"])
    if len(text) > QUOTE_EXCERPT:
        text = text[:QUOTE_EXCERPT] + "…"
    return {"id": quoted.id, "sender_name": sender_name(session, quoted), "excerpt": text}


def post_message(session: Session, hub, chat: Chat, **fields) -> Message:
    """Persists a message, bumps the chat and broadcasts ``message.created``."""
    msg = Message(chat_id=chat.id, **fields)
    session.add(msg)
    session.flush()
    chat.updated_at = msg.created_at
    session.commit()
    hub.publish(
        member_user_ids(session, chat.id),
        {"type": "message.created", "message": message_dict(session, msg)},
    )
    hub.message_created(session, msg)
    return msg


LIVE_TOOL_TAIL = 3
"""Recent streaming tools whose full input/output stays in live WS updates."""


def slim_broadcast(data: dict) -> dict:
    """Keeps ``message.updated`` WebSocket frames compact.

    Finished replies reuse :func:`trim_trace` (the UI fetches full process
    details on demand when expanded). Streaming replies keep full input/output
    on still-running tools and the most recent :data:`LIVE_TOOL_TAIL` tools,
    dropping bulky input/output from older finished tools so long multi-tool
    runs do not resend hundreds of kilobytes on every step.
    """
    if data["status"] != "streaming":
        return trim_trace(data)
    meta = data["meta"]
    tools = meta.get("tools") or []
    cutoff = len(tools) - LIVE_TOOL_TAIL
    if cutoff <= 0:
        return data
    changed = False
    slim_tools = []
    for idx, t in enumerate(tools):
        if idx < cutoff and t.get("ok") is not None and ("input" in t or "output" in t):
            changed = True
            slim_tools.append({k: v for k, v in t.items() if k not in ("input", "output")})
        else:
            slim_tools.append(t)
    if not changed:
        return data
    return dict(data, meta=dict(meta, tools=slim_tools))


def broadcast_update(session: Session, hub, msg: Message) -> None:
    """Broadcasts ``message.updated`` with a bandwidth-friendly payload."""
    hub.publish(
        member_user_ids(session, msg.chat_id),
        {"type": "message.updated", "message": slim_broadcast(message_dict(session, msg))},
    )


def open_dm(session: Session, user_id: int, bot_id: int, project_id: int | None = None) -> Chat:
    """Returns the user's DM with a bot for a project (or none), creating it if needed."""
    mine = select(ChatMember.chat_id).where(ChatMember.user_id == user_id)
    chat = session.scalar(
        select(Chat)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(
            Chat.kind == "dm",
            Chat.id.in_(mine),
            ChatMember.bot_id == bot_id,
            Chat.project_id.is_(None) if project_id is None else Chat.project_id == project_id,
        )
    )
    if chat is None:
        chat = Chat(kind="dm", title="", project_id=project_id, created_by=user_id)
        session.add(chat)
        session.flush()
        session.add_all(
            [
                ChatMember(chat_id=chat.id, user_id=user_id),
                ChatMember(chat_id=chat.id, bot_id=bot_id, added_by=user_id),
            ]
        )
        session.commit()
    return chat
