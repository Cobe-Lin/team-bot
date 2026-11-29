"""Memory scoping, CRUD, prompt formatting and realtime notifications."""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from team_bot.db import utcnow
from team_bot.models import Bot, Chat, ChatMember, Memory, Project, User

ScopeKind = Literal["project", "bot"]

MAX_MEMORIES_PER_SCOPE = 100
"""Maximum memory entries stored per project or per (user, bot) pair."""

TITLE_MAX = 120
"""Maximum length of a memory title."""

CONTENT_MAX = 4000
"""Maximum length of a single memory entry's body."""

CATEGORY_MAX = 32
"""Maximum length of a memory category label."""

PROMPT_MEMORY_CHARS = 12000
"""Character budget of memory content rendered in full in the system prompt."""

PROJECT_CATEGORIES = ("架构决策", "项目约定", "环境与部署", "业务背景", "踩坑记录", "其他")
BOT_CATEGORIES = ("用户偏好", "工作习惯", "个人背景", "协作约定", "长期事项", "其他")

_SHANGHAI = ZoneInfo("Asia/Shanghai")


class MemoryLimitError(Exception):
    """Raised when a scope already holds ``MAX_MEMORIES_PER_SCOPE`` memories."""


@dataclass(frozen=True)
class MemoryScope:
    """Identifies one isolated memory store.

    Attributes:
        scope: ``project`` for group chats, ``bot`` for personal DMs.
        project_id: Target project id when ``scope == "project"``.
        user_id: Human owner id when ``scope == "bot"``.
        bot_id: Bot id when ``scope == "bot"``.
    """

    scope: ScopeKind
    project_id: int | None = None
    user_id: int | None = None
    bot_id: int | None = None

    @property
    def lock_key(self) -> tuple:
        """Hashable key serializing concurrent writes to the same store."""
        if self.scope == "project":
            return ("project", self.project_id)
        return ("bot", self.user_id, self.bot_id)

    def matches(self, memory: Memory) -> bool:
        """Whether ``memory`` belongs to this exact scope."""
        if memory.scope != self.scope:
            return False
        if self.scope == "project":
            return memory.project_id == self.project_id
        return memory.user_id == self.user_id and memory.bot_id == self.bot_id


def scope_for_chat(session: Session, chat: Chat) -> MemoryScope | None:
    """Resolves the automatic memory scope for ``chat``.

    * Group chat → project-level memory for ``chat.project_id``.
    * Personal DM → bot-level memory isolated to ``(human_user_id, bot_id)``.
    """
    if chat.kind == "group":
        if chat.project_id is None:
            return None
        return MemoryScope("project", project_id=chat.project_id)
    if chat.kind == "dm":
        user_id = session.scalar(
            select(ChatMember.user_id)
            .where(ChatMember.chat_id == chat.id, ChatMember.user_id.is_not(None))
            .limit(1)
        )
        bot_id = session.scalar(
            select(ChatMember.bot_id)
            .where(ChatMember.chat_id == chat.id, ChatMember.bot_id.is_not(None))
            .limit(1)
        )
        if user_id is None or bot_id is None:
            return None
        return MemoryScope("bot", user_id=user_id, bot_id=bot_id)
    return None


def scope_label(session: Session, scope: MemoryScope) -> str:
    """Human-readable label describing ``scope``."""
    if scope.scope == "project":
        project = session.get(Project, scope.project_id) if scope.project_id else None
        return f"项目「{project.name}」记忆" if project else "项目级记忆"
    bot = session.get(Bot, scope.bot_id) if scope.bot_id else None
    return f"与 {bot.name} 的个人记忆" if bot else "个人私聊记忆"


def _scope_query(scope: MemoryScope):
    stmt = select(Memory).where(Memory.scope == scope.scope)
    if scope.scope == "project":
        return stmt.where(Memory.project_id == scope.project_id)
    return stmt.where(Memory.user_id == scope.user_id, Memory.bot_id == scope.bot_id)


def list_memories(session: Session, scope: MemoryScope) -> list[Memory]:
    """Returns all memories in ``scope``, most recently updated first."""
    return list(
        session.scalars(_scope_query(scope).order_by(Memory.updated_at.desc(), Memory.id.desc()))
    )


def count_memories(session: Session, scope: MemoryScope) -> int:
    """Counts entries stored in ``scope``."""
    return session.scalar(select(func.count()).select_from(_scope_query(scope).subquery())) or 0


def search_memories(session: Session, scope: MemoryScope, query: str) -> list[Memory]:
    """Finds memories in ``scope`` matching every whitespace-separated keyword."""
    words = [w.lower() for w in query.split()[:5] if w.strip()]
    items = list_memories(session, scope)
    if not words:
        return items
    matched: list[Memory] = []
    for item in items:
        haystack = f"{item.category} {item.title} {item.content}".lower()
        if all(w in haystack for w in words):
            matched.append(item)
    return matched


def find_by_title(session: Session, scope: MemoryScope, title: str) -> Memory | None:
    """Finds an existing memory in ``scope`` with the same title (case-insensitive)."""
    needle = " ".join(title.split()).lower()
    if not needle:
        return None
    for item in list_memories(session, scope):
        if " ".join(item.title.split()).lower() == needle:
            return item
    return None


def _clean_text(value: str, limit: int) -> str:
    return value.strip()[:limit]


def _clean_title(value: str) -> str:
    return " ".join(value.split())[:TITLE_MAX]


def save_memory(
    session: Session,
    scope: MemoryScope,
    *,
    title: str,
    content: str,
    category: str = "",
    source: str = "manual",
    user_id: int | None = None,
    bot_id: int | None = None,
    chat_id: int | None = None,
) -> tuple[Memory, bool]:
    """Creates a memory or updates an existing entry with the same title.

    Args:
        session: Open database session (caller commits).
        scope: Target memory scope.
        title: Short title; required.
        content: Body text; required.
        category: Optional short category label.
        source: ``manual``, ``bot`` or ``auto``.
        user_id: Human who wrote it or triggered the turn, if any.
        bot_id: Bot that saved it via MCP tool, if any.
        chat_id: Source chat id, if any.

    Returns:
        ``(memory, created)`` where ``created`` is ``False`` when an entry with
        the same title was updated in place.

    Raises:
        ValueError: Title or content is blank.
        MemoryLimitError: ``scope`` already holds ``MAX_MEMORIES_PER_SCOPE``.
    """
    clean_title = _clean_title(title)
    clean_content = _clean_text(content, CONTENT_MAX)
    clean_category = _clean_title(category)[:CATEGORY_MAX]
    if not clean_title:
        raise ValueError("title_required")
    if not clean_content:
        raise ValueError("content_required")

    existing = find_by_title(session, scope, clean_title)
    now = utcnow()
    if existing is not None:
        existing.title = clean_title
        existing.content = clean_content
        if clean_category:
            existing.category = clean_category
        existing.source = source
        if user_id is not None:
            existing.created_by_user_id = user_id
        if bot_id is not None:
            existing.created_by_bot_id = bot_id
        if chat_id is not None:
            existing.source_chat_id = chat_id
        existing.updated_at = now
        session.flush()
        return existing, False

    if count_memories(session, scope) >= MAX_MEMORIES_PER_SCOPE:
        raise MemoryLimitError(f"记忆数量已达上限（{MAX_MEMORIES_PER_SCOPE} 条）")

    memory = Memory(
        scope=scope.scope,
        project_id=scope.project_id if scope.scope == "project" else None,
        user_id=scope.user_id if scope.scope == "bot" else None,
        bot_id=scope.bot_id if scope.scope == "bot" else None,
        category=clean_category,
        title=clean_title,
        content=clean_content,
        source=source,
        created_by_user_id=user_id,
        created_by_bot_id=bot_id,
        source_chat_id=chat_id,
        created_at=now,
        updated_at=now,
    )
    session.add(memory)
    session.flush()
    return memory, True


def update_memory(
    session: Session,
    memory: Memory,
    *,
    title: str | None = None,
    content: str | None = None,
    category: str | None = None,
    source: str | None = None,
    user_id: int | None = None,
    bot_id: int | None = None,
    chat_id: int | None = None,
) -> Memory:
    """Updates an existing memory entry in place (caller commits).

    Raises:
        ValueError: A supplied title or content is blank.
    """
    if title is not None:
        clean_title = _clean_title(title)
        if not clean_title:
            raise ValueError("title_required")
        memory.title = clean_title
    if content is not None:
        clean_content = _clean_text(content, CONTENT_MAX)
        if not clean_content:
            raise ValueError("content_required")
        memory.content = clean_content
    if category is not None:
        memory.category = _clean_title(category)[:CATEGORY_MAX]
    if source is not None:
        memory.source = source
    if user_id is not None:
        memory.created_by_user_id = user_id
    if bot_id is not None:
        memory.created_by_bot_id = bot_id
    if chat_id is not None:
        memory.source_chat_id = chat_id
    memory.updated_at = utcnow()
    session.flush()
    return memory


def delete_memory(session: Session, memory: Memory) -> None:
    """Deletes a memory entry (caller commits)."""
    session.delete(memory)
    session.flush()


def memory_digest(items: list[Memory]) -> str:
    """Hashes the content of ``items`` so resumed sessions detect memory changes."""
    if not items:
        return ""
    payload = [[m.id, m.category, m.title, m.content] for m in sorted(items, key=lambda x: x.id)]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def format_entry(memory: Memory) -> str:
    """Formats one memory entry as a concise Markdown bullet."""
    cat = f"[{memory.category}] " if memory.category else ""
    date = memory.updated_at.astimezone(_SHANGHAI).strftime("%Y-%m-%d")
    body = " ".join(memory.content.splitlines()) if "\n" not in memory.content else memory.content
    return f"- #{memory.id} {cat}{memory.title}（{date}）：{body}"


def format_entries(items: list[Memory], *, max_chars: int = PROMPT_MEMORY_CHARS) -> str:
    """Renders memories within ``max_chars``, indexing any older entries left out."""
    if not items:
        return ""
    shown: list[str] = []
    omitted: list[Memory] = []
    size = 0
    for item in items:
        line = format_entry(item)
        if shown and size + len(line) + 1 > max_chars:
            omitted.append(item)
            continue
        if len(line) > max_chars:
            line = line[:max_chars] + "…"
        shown.append(line)
        size += len(line) + 1
    if omitted:
        titles = "、".join(f"#{m.id} {m.title}" for m in omitted[:20])
        suffix = "…" if len(omitted) > 20 else ""
        shown.append(
            f"（另有 {len(omitted)} 条较早记忆未展开：{titles}{suffix}；"
            "需要时用 list_memories 查找）"
        )
    return "\n".join(shown)


def memory_prompt_section(session: Session, scope: MemoryScope, items: list[Memory]) -> str:
    """Builds the system-prompt section for ``scope`` and its current ``items``."""
    entries = format_entries(items)
    if scope.scope == "project":
        project = session.get(Project, scope.project_id) if scope.project_id else None
        name = f"「{project.name}」" if project else ""
        head = (
            f"## 项目级记忆\n"
            f"这是项目{name}的长期共享记忆（本项目下所有群聊与 Bot 共用，跨新话题持久保留）。\n"
            "写入原则——**宁缺毋滥**：系统后台会在对话静默后自动提炼高价值记忆，"
            "日常工作不要频繁调用 save_memory。仅当成员明确要求记住，或出现"
            "**跨多个未来新话题长期生效、且代码仓库里不易直接看出**的运维部署入口、"
            "全局规范、外部数据源长期口径陷阱，或已有记忆需要修正/删除时，"
            "才调用 team-bot MCP 的 save_memory / update_memory / delete_memory"
            "（查找全部用 list_memories）。\n"
            "严禁保存：单次 PR/commit 改动记录与单测数、临时待办或单次对账/排查的具体数值快照、"
            "代码里可直接读到的实现细节、一次性问答或调试过程、以及任何密码/API Key/Token/私钥；"
            "同类主题优先用 update_memory 合并精简。"
        )
        body = (
            f"当前已有项目记忆（共 {len(items)} 条）：\n{entries}"
            if entries
            else "（当前还没有项目记忆。）"
        )
        return f"{head}\n\n{body}"

    head = (
        "## 个人私聊记忆\n"
        "这是当前用户与你之间的专属长期记忆（仅在你们的私聊里可见，跨新话题持久保留，不会泄露给其他用户）。\n"
        "写入原则——**宁缺毋滥**：系统后台会在对话静默后自动提炼高价值记忆，"
        "平时不要轻易调用 save_memory。仅当用户**明确要求记住**，或明确表达了"
        "**跨多个未来无关话题长期适用**的回复风格/格式/协作规则、稳定个人设定，"
        "或已有记忆需要修正/删除时，才调用 team-bot MCP 的 "
        "save_memory / update_memory / delete_memory（查找全部用 list_memories）。\n"
        "严禁保存：当前正在做的具体任务/项目评估背景、交付物摘要或文档大纲与链接、"
        "仅凭单次对话细节过度推断出的「习惯/性格」、临时待办或一次性报错吐槽、"
        "以及任何密码/API Key/Token/私钥；同类偏好优先用 update_memory 合并精简。"
    )
    body = (
        f"当前已有个人记忆（共 {len(items)} 条）：\n{entries}"
        if entries
        else "（当前还没有个人记忆。）"
    )
    return f"{head}\n\n{body}"


def memory_update_snapshot(scope: MemoryScope, items: list[Memory]) -> str:
    """Concise memory snapshot injected into resumed ACP sessions when memories changed."""
    kind = "项目级记忆" if scope.scope == "project" else "个人私聊记忆"
    if not items:
        return f"{kind}已更新：当前没有保存的记忆条目。"
    return f"{kind}已更新，请以以下最新内容为准：\n{format_entries(items)}"


def creator_name(session: Session, memory: Memory) -> str | None:
    """Display name of whoever created/last updated ``memory``."""
    if memory.source == "auto":
        return None
    if memory.source == "bot" and memory.created_by_bot_id:
        bot = session.get(Bot, memory.created_by_bot_id)
        return bot.name if bot else None
    if memory.created_by_user_id:
        user = session.get(User, memory.created_by_user_id)
        return user.display_name if user else None
    return None


def recipient_user_ids(session: Session, scope: MemoryScope) -> list[int]:
    """Users whose open WebSocket tabs should be notified when ``scope`` changes."""
    if scope.scope == "bot":
        return [scope.user_id] if scope.user_id is not None else []
    ids: set[int] = set()
    if scope.project_id is not None:
        owner_id = session.scalar(select(Project.owner_id).where(Project.id == scope.project_id))
        if owner_id is not None:
            ids.add(owner_id)
        members = session.scalars(
            select(ChatMember.user_id)
            .join(Chat, Chat.id == ChatMember.chat_id)
            .where(Chat.project_id == scope.project_id, ChatMember.user_id.is_not(None))
        )
        ids.update(uid for uid in members if uid is not None)
    return sorted(ids)


def notify_memory_updated(
    session: Session, hub, scope: MemoryScope, chat_id: int | None = None
) -> None:
    """Broadcasts a ``memory.updated`` realtime event to users who can view ``scope``."""
    users = recipient_user_ids(session, scope)
    if not users:
        return
    hub.publish(
        users,
        {
            "type": "memory.updated",
            "scope": scope.scope,
            "project_id": scope.project_id,
            "bot_id": scope.bot_id,
            "chat_id": chat_id,
        },
    )
