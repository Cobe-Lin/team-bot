"""Background automatic memory extraction using the 后台助手 runtime.

After a bot finishes replying (debounced to coalesce multi-bot replies or
quick follow-ups), or immediately on topic reset / context compaction, the
extractor scans newly finished chat messages and asks the 后台助手 to distill
any durable project-level (group) or personal bot-level (DM) memories that are
not yet recorded.
"""

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from team_bot.chats.service import sender_name
from team_bot.harness.oneshot import OneShotError, complete, tool_runtime
from team_bot.memories.service import (
    BOT_CATEGORIES,
    PROJECT_CATEGORIES,
    MemoryLimitError,
    MemoryScope,
    delete_memory,
    find_by_title,
    format_entries,
    list_memories,
    notify_memory_updated,
    save_memory,
    scope_for_chat,
    update_memory,
)
from team_bot.models import Bot, Chat, Memory, Message, Project, User

log = logging.getLogger(__name__)

DEFAULT_DEBOUNCE_SECONDS = 60.0
"""Quiet window after a turn finishes before automatic extraction runs.

Waiting a minute lets multi-turn back-and-forth settle so transient mid-task
states are coalesced into a single pass rather than extracted turn by turn.
"""

_EXTRACT_MAX_MESSAGES = 30
"""Newest finished messages examined per extraction batch."""

_EXTRACT_MAX_CHARS = 12000
"""Character budget of the conversation transcript sent to the extractor."""

_MANUAL_RECENT_LIMIT = 20
"""Fallback message count when a user manually re-runs extraction."""

_MAX_OPS = 10
"""Cap on memory mutations applied from a single extraction reply."""

_MAX_AUTO_ADDS = 2
"""Cap on brand-new memories created by one automatic extraction pass."""

_MAX_MANUAL_ADDS = 4
"""Cap on brand-new memories created by one manual extraction pass."""

_MENTION_PREFIX_RE = re.compile(r"^(?:@\S+\s+)+")

_ACK_RE = re.compile(
    r"^(?:(?:好|好的|好滴|好嘞|收到|明白|明白了|了解|知道了|谢谢|感谢|多谢|辛苦|辛苦了|"
    r"行|可以|没问题|嗯|嗯嗯|哦|喔|继续|赞|棒|ok|okay|yes|yep|yeah|sure|got it|"
    r"thanks|thank you|thx|cool|nice|lgtm|👍|👌|🙏|✅)[\s!！。.,，~～]*)+$",
    re.IGNORECASE,
)

CompleteFn = Callable[[object, str, str], Awaitable[str]]


@dataclass(frozen=True)
class ExtractResult:
    """Outcome of one memory extraction run.

    Attributes:
        added: New memory entries created.
        updated: Existing memory entries updated.
        deleted: Outdated memory entries removed.
        skipped: Nothing to scan or runtime unavailable.
        error: Non-empty error code/message when extraction failed.
    """

    added: int = 0
    updated: int = 0
    deleted: int = 0
    skipped: bool = False
    error: str | None = None


@dataclass
class _Job:
    """Per-chat coalescing state for scheduled background extractions."""

    task: asyncio.Task | None = None
    pending: bool = False
    immediate: bool = False
    wake: asyncio.Event = field(default_factory=asyncio.Event)


_PROJECT_PROMPT = (
    "你是团队协作平台 team-bot 的记忆整理助手。请阅读下面项目「{project_name}」群聊的新增对话，"
    "结合【已有项目记忆】，严格判断是否真的有**极高价值、必须跨多个未来无关话题长期复用**的项目级信息"
    "需要新增、更新或删除。\n\n"
    '核心原则——**宁缺毋滥，默认返回 `{{"ops": []}}`**：\n'
    "- 绝大多数普通开发/排查/讨论对话都不应该新增记忆；一条记忆会长期注入后续所有不相关的新话题，"
    "噪音记忆会污染上下文。\n"
    "- 拿不准未来几周的全新话题里是否真的会反复用到时，一律不要记。\n"
    "- 宁可更新/合并进已有记忆（`update`），也不要为同类主题拆出零散条目；"
    "已有记忆若已过时或属于一次性旧待办，应主动 `delete`。\n\n"
    "仅在**同时满足**以下条件时才值得记住（准入门槛）：\n"
    "1. **跨话题长期复用**：后续多个独立新任务里都会受这条规则或事实影响。\n"
    "2. **代码仓库里不易直接看出**：不是打开代码或查 git log 就能看到的常规实现细节。\n"
    "3. **已有明确结论**：是团队确认过的约定/流程/避坑结论，或成员明确要求记住的事项。\n\n"
    "典型值得记的项目级信息：\n"
    "- 运维与部署入口/流程/服务器约定（不含密钥和明文密码）\n"
    "- 成员明确确立或纠正的长期全局规范（如「以后统一按……」「新代码禁止用旧表……」）\n"
    "- 代码本身看不出来的外部系统/第三方数据源长期口径陷阱或硬性限制\n"
    "- 重大且长期稳定的架构边界\n"
    "- 成员明确说「记住这个」的项目事项\n\n"
    "严禁记住以下内容（遇到直接跳过）：\n"
    "- 单次需求、Bug 修复或 PR/commit 的变更日志（如 commit hash、改了哪几个文件、新增了几个单测、"
    "某个页面按钮/卡片的局部改动）——这些属于 git 历史，不是记忆\n"
    "- 临时待办、单次排查或对账的具体数值快照（如某个月的销售额、订单数、差值明细、抽样行数）\n"
    "- 从代码、配置文件或已有文档里可直接读到的常规实现细节\n"
    "- 一次性问答、寒暄闲聊、临时报错调试过程、尚未定稿的讨论方案或中间草稿\n"
    "- 密码、API Key、Token、私钥等任何敏感凭据\n"
    "- 【已有项目记忆】中已包含或语义相近的信息（如有补充请 `update` 原条目，不要新建）\n\n"
    "写作要求：单条记忆保持精炼（2~4 句或简短要点），不要写成长篇排查报告或提交说明；"
    "每次最多新增 2 条。\n\n"
    "【已有项目记忆】\n{existing}\n\n"
    "【新增对话】\n{transcript}\n\n"
    "请只输出一个 JSON 对象，不要解释，不要调用任何工具。格式如下：\n"
    "{{\n"
    '  "ops": [\n'
    '    {{"action": "add", "category": "{categories}", '
    '"title": "简短标题（不超过40字）", "content": "精炼完整的记忆正文"}},\n'
    '    {{"action": "update", "id": 12, "category": "分类", '
    '"title": "标题", "content": "更新后的完整正文"}},\n'
    '    {{"action": "delete", "id": 12}}\n'
    "  ]\n"
    "}}\n"
    '如果没有满足高门槛条件的改动，必须返回 {{"ops": []}}。'
)

_BOT_PROMPT = (
    "你是团队协作平台 team-bot 的记忆整理助手。请阅读下面用户「{user_name}」与 Bot"
    "「{bot_name}」私聊的新增对话，结合【已有个人记忆】，严格判断是否真的有**极高价值、跨多个未来无关话题长期复用**"
    "的个人级信息需要新增、更新或删除。\n\n"
    '核心原则——**宁缺毋滥，默认返回 `{{"ops": []}}`**：\n'
    "- 绝大多数普通私聊对话都不需要新增记忆；每条个人记忆都会长期注入之后所有不相关的新话题，"
    "把某次具体任务写进个人记忆会严重干扰后续其他话题。\n"
    "- 拿不准以后完全不同的新话题里是否真的用得上时，一律不要记。\n"
    "- 同类偏好优先 `update` 合并精简；已有记忆若只是一次性旧任务/旧待办，应主动 `delete`。\n\n"
    "仅在满足以下高门槛条件时才值得记住：\n"
    "- 用户**明确表达或多次确认**的长期回复风格、篇幅、格式、语言或协作规则"
    "（如「口播稿控制在 700~800 字、口语化」「以后直接给结论不要铺垫」）\n"
    "- 用户稳定、跨任务通用的身份/角色/长期固定约束（如所在时区、固定常用工具链）\n"
    "- 用户明确说「记住这个」的长期约定\n\n"
    "严禁记住以下内容（遇到直接跳过）：\n"
    "- 某次对话正在做的具体任务、一次性项目/调研/采购评估背景、交付物摘要或文档大纲与链接"
    "（如「正在评估 XX 设备」「完成了 XX 方案共 N 章 M 个接口，飞书链接……」"
    "——那是单次工作记录，绝不能当个人记忆）\n"
    "- 仅凭用户单次提问或单次任务指令就过度脑补/归纳出的「性格/工作习惯」"
    "（例如某次让导出飞书表格、追问某个数据口径，除非用户明确说「以后都这样」，否则不要上升成长期偏好）\n"
    "- 临时待办、具体业务数值、一次性问答、寒暄闲聊、临时报错或平台吐槽\n"
    "- 密码、API Key、Token、私钥等任何敏感凭据\n"
    "- 【已有个人记忆】中已包含或语义相近的信息（如有补充请 `update` 原条目，不要新建）\n\n"
    "写作要求：单条记忆保持精炼（2~4 句或简短要点）；每次最多新增 2 条。\n\n"
    "【已有个人记忆】\n{existing}\n\n"
    "【新增对话】\n{transcript}\n\n"
    "请只输出一个 JSON 对象，不要解释，不要调用任何工具。格式如下：\n"
    "{{\n"
    '  "ops": [\n'
    '    {{"action": "add", "category": "{categories}", '
    '"title": "简短标题（不超过40字）", "content": "精炼完整的记忆正文"}},\n'
    '    {{"action": "update", "id": 5, "category": "分类", '
    '"title": "标题", "content": "更新后的完整正文"}},\n'
    '    {{"action": "delete", "id": 5}}\n'
    "  ]\n"
    "}}\n"
    '如果没有满足高门槛条件的改动，必须返回 {{"ops": []}}。'
)


def _extract_json(text: str) -> dict | None:
    """Returns the first JSON object embedded in ``text``, or ``None``."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _build_transcript(session: Session, rows: list[Message]) -> str:
    """Renders ``rows`` (oldest first) within ``_EXTRACT_MAX_CHARS``."""
    lines: list[str] = []
    size = 0
    for msg in reversed(rows):
        text = msg.content.strip()
        if not text:
            continue
        line = f"{sender_name(session, msg)}: {text}"
        if lines and size + len(line) + 2 > _EXTRACT_MAX_CHARS:
            break
        if len(line) > _EXTRACT_MAX_CHARS:
            line = line[:_EXTRACT_MAX_CHARS] + "…"
        lines.append(line)
        size += len(line) + 2
    return "\n\n".join(reversed(lines))


def _build_prompt(
    session: Session, scope: MemoryScope, existing: list[Memory], transcript: str
) -> str:
    existing_text = format_entries(existing) or "（暂无）"
    if scope.scope == "project":
        project = session.get(Project, scope.project_id) if scope.project_id else None
        return _PROJECT_PROMPT.format(
            project_name=project.name if project else "",
            existing=existing_text,
            transcript=transcript,
            categories="|".join(PROJECT_CATEGORIES),
        )
    user = session.get(User, scope.user_id) if scope.user_id else None
    bot = session.get(Bot, scope.bot_id) if scope.bot_id else None
    return _BOT_PROMPT.format(
        user_name=user.display_name if user else "用户",
        bot_name=bot.name if bot else "Bot",
        existing=existing_text,
        transcript=transcript,
        categories="|".join(BOT_CATEGORIES),
    )


def _is_trivial_batch(rows: list[Message]) -> bool:
    """Whether an automatic batch has no substantive human input worth extracting."""
    humans = [
        _MENTION_PREFIX_RE.sub("", m.content.strip()).strip()
        for m in rows
        if m.bot_id is None and m.user_id is not None
    ]
    if not humans:
        return True
    return all(not text or bool(_ACK_RE.match(text)) for text in humans)


def _apply_ops(
    session: Session,
    scope: MemoryScope,
    ops: list,
    chat_id: int,
    *,
    max_adds: int = _MAX_AUTO_ADDS,
) -> tuple[int, int, int]:
    """Applies validated extraction ops within ``scope``; returns ``(added, updated, deleted)``."""
    added = updated = deleted = 0
    for op in ops[:_MAX_OPS]:
        if not isinstance(op, dict):
            continue
        action = str(op.get("action") or "").strip().lower()
        if action == "add":
            title = str(op.get("title") or "").strip()
            content = str(op.get("content") or "").strip()
            category = str(op.get("category") or "").strip()
            if not title or not content:
                continue
            if added >= max_adds and find_by_title(session, scope, title) is None:
                log.info("memory add capped (%d) for %s: %s", max_adds, scope.lock_key, title)
                continue
            try:
                _, created = save_memory(
                    session,
                    scope,
                    title=title,
                    content=content,
                    category=category,
                    source="auto",
                    chat_id=chat_id,
                )
            except (ValueError, MemoryLimitError) as exc:
                log.info("memory add skipped for %s: %s", scope.lock_key, exc)
                continue
            if created:
                added += 1
            else:
                updated += 1
        elif action == "update":
            try:
                mid = int(op.get("id"))
            except (TypeError, ValueError):
                continue
            mem = session.get(Memory, mid)
            if mem is None or not scope.matches(mem):
                continue
            content = str(op.get("content") or "").strip()
            title = str(op["title"]).strip() if op.get("title") is not None else None
            category = str(op["category"]).strip() if op.get("category") is not None else None
            if not content and not title:
                continue
            try:
                update_memory(
                    session,
                    mem,
                    title=title or None,
                    content=content or None,
                    category=category,
                    source="auto",
                    chat_id=chat_id,
                )
            except ValueError:
                continue
            updated += 1
        elif action == "delete":
            try:
                mid = int(op.get("id"))
            except (TypeError, ValueError):
                continue
            mem = session.get(Memory, mid)
            if mem is None or not scope.matches(mem):
                continue
            delete_memory(session, mem)
            deleted += 1
    return added, updated, deleted


class MemoryExtractor:
    """Coalesces and runs background memory extractions per chat and scope.

    Args:
        app_state: FastAPI ``app.state``.
        debounce_seconds: Quiet period after a normal turn before extracting.
        complete_fn: Optional override for ``harness.oneshot.complete`` (tests).
    """

    def __init__(
        self,
        app_state,
        *,
        debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
        complete_fn: CompleteFn | None = None,
    ) -> None:
        """Creates an idle extractor; call :meth:`bind` on startup."""
        self._state = app_state
        self.debounce_seconds = debounce_seconds
        self.complete_fn: CompleteFn = complete_fn or complete
        self._loop: asyncio.AbstractEventLoop | None = None
        self._jobs: dict[int, _Job] = {}
        self._scope_locks: dict[tuple, asyncio.Lock] = {}
        self._closing = False

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Binds background tasks to the server's running event loop."""
        self._loop = loop
        self._closing = False

    def schedule(self, chat_id: int, *, immediate: bool = False) -> None:
        """Schedules an asynchronous extraction for ``chat_id``; thread-safe.

        Args:
            chat_id: The chat whose new messages should be scanned.
            immediate: Skip the debounce window (topic reset, compaction).
        """
        if self._loop is None or self._closing:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._schedule(chat_id, immediate)
        else:
            self._loop.call_soon_threadsafe(self._schedule, chat_id, immediate)

    def _schedule(self, chat_id: int, immediate: bool) -> None:
        if self._closing:
            return
        job = self._jobs.setdefault(chat_id, _Job())
        job.pending = True
        if immediate:
            job.immediate = True
        job.wake.set()
        if job.task is None or job.task.done():
            job.task = asyncio.create_task(self._work(chat_id, job))

    async def _work(self, chat_id: int, job: _Job) -> None:
        try:
            while True:
                if not job.immediate and self.debounce_seconds > 0:
                    job.wake.clear()
                    try:
                        await asyncio.wait_for(job.wake.wait(), timeout=self.debounce_seconds)
                        if self._closing:
                            return
                        if not job.immediate:
                            continue
                    except TimeoutError:
                        pass
                if self._closing:
                    return
                job.pending = False
                job.immediate = False
                try:
                    await self.extract_chat(chat_id)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - background work must never crash the server
                    log.exception("memory extraction failed: chat=%s", chat_id)
                if not job.pending and not job.immediate:
                    return
        finally:
            if self._jobs.get(chat_id) is job:
                self._jobs.pop(chat_id, None)

    def _runtime_ready(self, session: Session) -> bool:
        """Whether the 后台助手's configured harness is registered."""
        if self.complete_fn is not complete:
            return True
        try:
            rt = tool_runtime(session, self._state.cipher, self._state.settings.home)
        except OneShotError:
            return False
        return self._state.harnesses.get(rt.harness) is not None

    async def extract_chat(
        self, chat_id: int, *, force_recent: bool = False, user_id: int | None = None
    ) -> ExtractResult:
        """Scans newly finished messages in ``chat_id`` and updates its memories.

        Args:
            chat_id: Chat to inspect.
            force_recent: When ``True`` and ``memory_cursor`` is already at the
                latest message, re-scan the newest messages against existing
                memories (used by the manual "提炼记忆" button).
            user_id: Optional member who triggered manual extraction.

        Returns:
            Counts of added, updated and deleted memories, or skip/error status.
        """
        with self._state.session_factory() as session:
            chat = session.get(Chat, chat_id)
            if chat is None:
                return ExtractResult(skipped=True)
            scope = scope_for_chat(session, chat)
            if scope is None:
                return ExtractResult(skipped=True)
            if not self._runtime_ready(session):
                log.debug(
                    "memory extraction skipped for chat %s: tool harness unavailable", chat_id
                )
                return ExtractResult(skipped=True, error="memory_unavailable")

        lock = self._scope_locks.setdefault(scope.lock_key, asyncio.Lock())
        async with lock:
            with self._state.session_factory() as session:
                chat = session.get(Chat, chat_id)
                if chat is None:
                    return ExtractResult(skipped=True)
                open_reply = session.scalar(
                    select(func.min(Message.id)).where(
                        Message.chat_id == chat_id, Message.status == "streaming"
                    )
                )
                latest = session.scalar(
                    select(func.max(Message.id)).where(Message.chat_id == chat_id)
                )
                upto = open_reply - 1 if open_reply else (latest or 0)
                if upto <= 0:
                    return ExtractResult(skipped=True)

                base = select(Message).where(
                    Message.chat_id == chat_id,
                    Message.id <= upto,
                    Message.kind == "text",
                    Message.status == "done",
                    Message.content != "",
                )
                rows = list(
                    session.scalars(
                        base.where(Message.id > chat.memory_cursor)
                        .order_by(Message.id.desc())
                        .limit(_EXTRACT_MAX_MESSAGES)
                    )
                )[::-1]
                if not rows and force_recent:
                    rows = list(
                        session.scalars(
                            base.order_by(Message.id.desc()).limit(_MANUAL_RECENT_LIMIT)
                        )
                    )[::-1]
                if not rows or (not force_recent and _is_trivial_batch(rows)):
                    if upto > chat.memory_cursor:
                        chat.memory_cursor = upto
                        session.commit()
                    return ExtractResult(skipped=True)

                transcript = _build_transcript(session, rows)
                if not transcript:
                    if upto > chat.memory_cursor:
                        chat.memory_cursor = upto
                        session.commit()
                    return ExtractResult(skipped=True)

                existing = list_memories(session, scope)
                prompt = _build_prompt(session, scope, existing, transcript)
                attr_user = (
                    user_id
                    if user_id is not None
                    else scope.user_id
                    or next((m.user_id for m in reversed(rows) if m.user_id is not None), None)
                )
                attr_project = chat.project_id

            try:
                if self.complete_fn is complete:
                    reply = await complete(
                        self._state,
                        prompt,
                        "",
                        user_id=attr_user,
                        chat_id=chat_id,
                        project_id=attr_project,
                        source="memory_extract",
                    )
                else:
                    reply = await self.complete_fn(self._state, prompt, "")
            except OneShotError as exc:
                log.warning("memory extraction failed for chat %s: %s", chat_id, exc)
                return ExtractResult(error="memory_extract_failed")

            data = _extract_json(reply)
            ops = data.get("ops") if isinstance(data, dict) else None
            if not isinstance(ops, list):
                log.warning("memory extraction returned non-JSON for chat %s", chat_id)
                if not force_recent:
                    with self._state.session_factory() as session:
                        if (chat := session.get(Chat, chat_id)) is not None:
                            chat.memory_cursor = max(chat.memory_cursor, upto)
                            session.commit()
                return ExtractResult(error="memory_extract_failed")

            with self._state.session_factory() as session:
                chat = session.get(Chat, chat_id)
                if chat is None:
                    return ExtractResult(skipped=True)
                max_adds = _MAX_MANUAL_ADDS if force_recent else _MAX_AUTO_ADDS
                added, updated, deleted = _apply_ops(
                    session, scope, ops, chat_id, max_adds=max_adds
                )
                chat.memory_cursor = max(chat.memory_cursor, upto)
                session.commit()
                if added or updated or deleted:
                    notify_memory_updated(session, self._state.hub, scope, chat_id=chat_id)
            return ExtractResult(added=added, updated=updated, deleted=deleted)

    async def drain(self) -> None:
        """Waits for every scheduled extraction task to finish (tests)."""
        while tasks := [j.task for j in self._jobs.values() if j.task and not j.task.done()]:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self) -> None:
        """Cancels pending extractions and waits for them to stop."""
        self._closing = True
        for job in list(self._jobs.values()):
            job.pending = False
            job.immediate = False
            job.wake.set()
            if job.task and not job.task.done():
                job.task.cancel()
        tasks = [j.task for j in self._jobs.values() if j.task]
        if tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.gather(*tasks, return_exceptions=True)
        self._jobs.clear()
