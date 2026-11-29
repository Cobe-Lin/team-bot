"""Runs bot turns in chats: one lane per (chat, bot), streamed through the hub.

Messages that arrive while a bot is busy are batched into its next turn, so a
bot always sees everything said since it last spoke.

Turns also wait (state ``queued``) for:

* a free slot, when ``max_turns`` turns already run on the server;
* the same bot working in the same project folder from another chat, so two
  conversations never edit one checkout at once. Private scratch folders and
  git worktrees are per chat and never wait.
"""

import asyncio
import contextlib
import json
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from team_bot.chats.context import TurnContext, build_context
from team_bot.chats.service import broadcast_update, member_user_ids, post_message, sender_name
from team_bot.chats.worktree import WorktreeError
from team_bot.extensions.compat import NATIVE_PLUGIN_HARNESSES
from team_bot.harness.base import (
    Approver,
    McpServerSpec,
    SessionId,
    TextDelta,
    Thinking,
    ToolFinished,
    ToolRequest,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
)
from team_bot.harness.runlog import RunLog
from team_bot.models import Attachment, Bot, Chat, ChatMember, Meeting, Message, Schedule, User
from team_bot.usage.service import record_usage

log = logging.getLogger(__name__)

SAVE_EVERY = 1.5
"""Seconds between snapshots of a streaming reply, so a reload sees recent text."""

_PREVIEW = 2000
"""Characters of tool input/output kept on the message for the UI."""

_THINKING_MAX = 20000
"""Characters of reasoning kept on the message."""

COMPACT_PROMPT = (
    "[team-bot 指令：压缩上下文] 你的对话上下文需要压缩。请把到目前为止的对话写成一份交接摘要，"
    "之后你会在一个全新的会话里只凭这份摘要继续工作。摘要须包含：\n"
    "1. 用户的目标和要求（保留关键约束的原话）\n"
    "2. 已完成的工作和得出的结论\n"
    "3. 正在进行的工作和下一步\n"
    "4. 关键的文件路径、命令、数据、链接和决定\n"
    "5. 尚未解决的问题\n"
    "只输出摘要本身：不要调用工具，不要继续做别的事。用 Markdown，精炼，不超过 1500 字。"
)
"""Asks a bot to sum up its conversation before its session is dropped."""

HISTORY_CHARS = 30000
"""Most recent characters of a conversation handed to a fresh native session."""

_HISTORY_SCAN = 400
"""Newest messages looked at when building that handoff."""

QUOTE_CHARS = 20000
"""Characters of a quoted message handed to the bot."""

INBOUND_MAX = 30
"""Most unseen messages handed to the bot in full; older ones are only pointed at."""

INBOUND_CHARS = 30000
"""Characters of unseen messages handed to the bot in full."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _preview(value: object) -> str:
    """Shortens a tool input or output for display."""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        except (TypeError, ValueError):
            value = str(value)
    return value if len(value) <= _PREVIEW else value[:_PREVIEW] + "\n…"


def _private(tool_name: str) -> bool:
    """Tools whose input/output must not be shown to every chat member."""
    return "get_secret" in tool_name


def recover_interrupted(session: Session) -> int:
    """Marks replies left streaming by a previous process as interrupted.

    Returns:
        How many messages were fixed.
    """
    stale = list(session.scalars(select(Message).where(Message.status == "streaming")))
    for msg in stale:
        msg.status = "interrupted"
        msg.meta = {**(msg.meta or {}), "error": "服务重启，本次运行已中断", "finished_at": _now()}
    session.commit()
    return len(stale)


@dataclass
class Run:
    """A turn in progress, handed to approver and MCP factories.

    Attributes:
        run_id: Unique id, also the run log name.
        chat_id: Chat the turn belongs to.
        bot_id: Bot taking the turn.
        message_id: The bot's streaming reply message.
        token: Secret the team-bot MCP proxy presents for this turn.
        trigger_user_id: Human whose message started the turn, if any.
        context: Resolved static inputs.
        attachments: Files the bot sent with ``send_file``, shown on the reply.
    """

    run_id: str
    chat_id: int
    bot_id: int
    message_id: int
    trigger_user_id: int | None
    context: TurnContext
    source: str = "dm"
    project_id: int | None = None
    control: TurnControl = field(default_factory=TurnControl)
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    attachments: list[dict] = field(default_factory=list)


async def _allow_all(_: ToolRequest) -> bool:
    return True


@dataclass
class _Lane:
    """One bot's turn queue in one chat.

    Attributes:
        pending: Another turn is wanted after the current one.
        task: The worker draining the lane.
        run: The turn in progress.
        queued: Set while the next turn waits for a slot or the folder.
        requesters: Who asked for the pending turn (``None``: a schedule).
        dropped: ``{user id: newest message id}`` a user withdrew by stopping
            the bot; those messages are skipped instead of answered.
        compact_by: Set when a member asked the bot to compact its context;
            the next turn writes the summary instead of answering messages.
    """

    pending: bool = False
    task: asyncio.Task | None = None
    run: Run | None = None
    queued: asyncio.Event | None = None
    requesters: set[int | None] = field(default_factory=set)
    dropped: dict[int, int] = field(default_factory=dict)
    compact_by: int | None = None


class ChatRunner:
    """Schedules and executes bot turns.

    Args:
        app_state: The FastAPI ``app.state`` (settings, cipher, hub, harnesses,
            session factory); read lazily so tests can swap pieces.
    """

    def __init__(self, app_state) -> None:
        """Creates an idle runner."""
        self._state = app_state
        self._lanes: dict[tuple[int, int], _Lane] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runs: dict[str, Run] = {}
        self._slots: asyncio.Semaphore | None = None
        self._folders: dict[tuple, asyncio.Lock] = {}
        self.approver_factory: Callable[[Run], Approver] = lambda run: _allow_all
        self.mcp_factory: Callable[[Run], list[McpServerSpec]] = lambda run: []

    def run_for_token(self, token: str) -> Run | None:
        """Returns the in-progress turn owning an MCP run token."""
        return self._runs.get(token) if token else None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Sets the loop turns run on."""
        self._loop = loop

    def submit(self, chat_id: int, bot_id: int, user_id: int | None = None) -> None:
        """Schedules a turn for the bot; safe to call from any thread.

        Args:
            chat_id: The chat.
            bot_id: The bot to wake.
            user_id: Who asked; ``None`` for schedules and other system wakes.
        """
        if self._loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._submit(chat_id, bot_id, user_id)
        else:
            self._loop.call_soon_threadsafe(self._submit, chat_id, bot_id, user_id)

    def compact(self, chat_id: int, bot_id: int, user_id: int) -> None:
        """Schedules a context compaction for the bot; safe from any thread.

        The bot sums up its conversation in a reply; once that is done its
        native session is dropped and the next turn starts from the summary.

        Args:
            chat_id: The chat.
            bot_id: The bot whose context is compacted.
            user_id: The member who asked.
        """
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._submit_compact, chat_id, bot_id, user_id)

    def _submit_compact(self, chat_id: int, bot_id: int, user_id: int) -> None:
        lane = self._lanes.setdefault((chat_id, bot_id), _Lane())
        lane.compact_by = user_id
        lane.pending = True
        if lane.task is None or lane.task.done():
            lane.task = asyncio.create_task(self._work(chat_id, bot_id, lane))

    def interrupt(
        self,
        chat_id: int,
        bot_id: int | None = None,
        by_user: int | None = None,
        upto: int = 0,
    ) -> None:
        """Stops the running turn(s) in a chat.

        Args:
            chat_id: The chat.
            bot_id: Only this bot; ``None`` for every bot in the chat.
            by_user: The member pressing stop. Only their own queued requests
                are dropped (messages up to ``upto``); other members' queued
                requests still get their turn. ``None`` drops all queued work
                (chat deleted, bot removed).
            upto: Newest message id in the chat when stop was pressed.
        """
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._interrupt, chat_id, bot_id, by_user, upto)

    def busy_bots(self, chat_id: int) -> list[int]:
        """Bots currently taking a turn, or queued for one, in the chat."""
        return [
            b for (c, b), lane in self._lanes.items() if c == chat_id and (lane.run or lane.queued)
        ]

    def queued_bots(self, chat_id: int) -> list[int]:
        """Bots waiting for a free slot or their project folder in the chat."""
        return [b for (c, b), lane in self._lanes.items() if c == chat_id and lane.queued]

    async def drain(self) -> None:
        """Waits for every lane to go idle (tests and shutdown)."""
        while tasks := [ln.task for ln in self._lanes.values() if ln.task and not ln.task.done()]:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self) -> None:
        """Interrupts all turns and waits for them to finish."""
        for lane in self._lanes.values():
            lane.pending = False
            if lane.run:
                lane.run.control.interrupt()
        await self.drain()

    def _submit(self, chat_id: int, bot_id: int, user_id: int | None = None) -> None:
        lane = self._lanes.setdefault((chat_id, bot_id), _Lane())
        lane.pending = True
        lane.requesters.add(user_id)
        if lane.task is None or lane.task.done():
            lane.task = asyncio.create_task(self._work(chat_id, bot_id, lane))

    def _interrupt(self, chat_id: int, bot_id: int | None, by_user: int | None, upto: int) -> None:
        for (c, b), lane in self._lanes.items():
            if c != chat_id or (bot_id is not None and b != bot_id):
                continue
            if by_user is None:
                lane.requesters.clear()
                lane.compact_by = None
            else:
                lane.requesters.discard(by_user)
                if lane.compact_by == by_user:
                    lane.compact_by = None
                lane.dropped[by_user] = max(upto, lane.dropped.get(by_user, 0))
            lane.pending = bool(lane.requesters) or lane.compact_by is not None
            if lane.queued and not lane.pending:
                lane.queued.set()  # nobody else is waiting for it: give up the wait
            if lane.run:
                lane.run.control.interrupt()

    def _slot_pool(self) -> asyncio.Semaphore | None:
        """The server-wide turn limit, or ``None`` when unlimited."""
        limit = getattr(self._state.settings, "max_turns", 0) or 0
        if limit <= 0:
            return None
        if self._slots is None:
            self._slots = asyncio.Semaphore(limit)
        return self._slots

    @staticmethod
    def _folder_key(chat: Chat, member: ChatMember) -> tuple | None:
        """What a turn must hold so a bot never works one project folder twice.

        ``None`` when the turn works in a folder of its own: a chat without a
        project (private scratch folder) or a bot in its own git worktrees.
        """
        if chat.project_id is None or member.worktree:
            return None
        return (member.bot_id, chat.project_id)

    async def _acquire(
        self, chat_id: int, bot_id: int, lane: _Lane, key: tuple | None
    ) -> tuple[asyncio.Lock | None, asyncio.Semaphore | None] | None:
        """Waits for the project folder and a free slot.

        Returns:
            The held ``(folder lock, slot pool)`` to release afterwards, or
            ``None`` when the wait was abandoned by a stop.
        """
        lock = self._folders.setdefault(key, asyncio.Lock()) if key else None
        slots = self._slot_pool()
        if not (lock and lock.locked()) and not (slots and slots.locked()):
            if lock:
                await lock.acquire()
            if slots:
                await slots.acquire()
            return lock, slots
        lane.queued = stop = asyncio.Event()
        with self._state.session_factory() as session:
            self._status(session, chat_id, bot_id, "queued")
        held: list = []
        try:
            for gate in (lock, slots):
                if gate is None:
                    continue
                got = asyncio.ensure_future(gate.acquire())
                halt = asyncio.ensure_future(stop.wait())
                await asyncio.wait({got, halt}, return_when=asyncio.FIRST_COMPLETED)
                halt.cancel()
                if not got.done():
                    got.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await got
                if got.done() and not got.cancelled():
                    held.append(gate)
                if stop.is_set():
                    for gate in held:
                        gate.release()
                    return None
            return lock, slots
        finally:
            lane.queued = None
            if stop.is_set():
                with self._state.session_factory() as session:
                    self._status(session, chat_id, bot_id, "idle")

    async def _work(self, chat_id: int, bot_id: int, lane: _Lane) -> None:
        while lane.pending:
            lane.pending = False
            try:
                await self._turn(chat_id, bot_id, lane)
            except Exception:
                log.exception("turn failed: chat=%s bot=%s", chat_id, bot_id)
            finally:
                lane.run = None

    def _status(self, session: Session, chat_id: int, bot_id: int, state: str) -> None:
        self._state.hub.publish(
            member_user_ids(session, chat_id),
            {"type": "bot.status", "chat_id": chat_id, "bot_id": bot_id, "state": state},
        )

    async def _turn(self, chat_id: int, bot_id: int, lane: _Lane) -> None:
        with self._state.session_factory() as session:
            chat = session.get(Chat, chat_id)
            member = session.scalar(
                select(ChatMember).where(ChatMember.chat_id == chat_id, ChatMember.bot_id == bot_id)
            )
            if chat is None or member is None:
                return
            key = self._folder_key(chat, member)
        held = await self._acquire(chat_id, bot_id, lane, key)
        if held is None:
            return
        try:
            await self._take_turn(chat_id, bot_id, lane)
        finally:
            for gate in held:
                if gate is not None:
                    gate.release()

    async def _take_turn(self, chat_id: int, bot_id: int, lane: _Lane) -> None:
        state = self._state
        if lane.compact_by is not None:
            by, lane.compact_by = lane.compact_by, None
            # Messages that asked for a turn meanwhile are answered afterwards.
            lane.pending = lane.pending or bool(lane.requesters)
            await self._compact(chat_id, bot_id, lane, by)
            return
        lane.requesters.clear()
        dropped, lane.dropped = lane.dropped, {}
        with state.session_factory() as session:
            chat = session.get(Chat, chat_id)
            member = session.scalar(
                select(ChatMember).where(ChatMember.chat_id == chat_id, ChatMember.bot_id == bot_id)
            )
            bot = session.get(Bot, bot_id)
            if chat is None or member is None or bot is None:
                return
            new = list(
                session.scalars(
                    select(Message)
                    .where(Message.chat_id == chat_id, Message.id > member.last_seen_message_id)
                    .order_by(Message.id)
                )
            )
            if not new:
                return
            member.last_seen_message_id = new[-1].id
            inbound = [
                m
                for m in self._ready(session, member, new)
                if m.user_id is None or m.id > dropped.get(m.user_id, 0)
            ]
            if not inbound:
                session.commit()
                return
            prompt = self._prompt(session, chat, inbound)
            self._restore_session(session, chat, member, inbound)
            try:
                ctx = build_context(session, state.cipher, state.settings.home, chat, member)
            except WorktreeError as exc:
                failed = post_message(
                    session, state.hub, chat, bot_id=bot_id, content="", status="streaming"
                )
                error = f"没能准备独立工作区（git worktree）：{exc}"
                self._finish(session, failed, "error", {"tools": []}, error=error)
                return
            history, carried = self._history(session, member, inbound[0].id - 1)
            reply = post_message(
                session, state.hub, chat, bot_id=bot_id, content="", status="streaming"
            )
            trigger, source = self._attribution(session, chat, inbound)
            run = Run(
                uuid.uuid4().hex,
                chat_id,
                bot_id,
                reply.id,
                trigger,
                ctx,
                source=source,
                project_id=chat.project_id,
            )
            lane.run = run
            self._runs[run.token] = run
            self._status(session, chat_id, bot_id, "running")
            try:
                await self._execute(session, bot, member, reply, run, prompt, history, carried)
            finally:
                self._runs.pop(run.token, None)
                self._status(session, chat_id, bot_id, "idle")

    async def _compact(self, chat_id: int, bot_id: int, lane: _Lane, by: int) -> None:
        """Has the bot sum up its conversation, then starts it afresh from that.

        The summary is an ordinary reply marked ``meta.compact``. Only when it
        finishes does the bot drop its native session and begin a new topic
        at the summary, which the next fresh session gets handed over (see
        :meth:`_history`). A stopped or failed summary changes nothing.
        """
        state = self._state
        with state.session_factory() as session:
            chat = session.get(Chat, chat_id)
            member = session.scalar(
                select(ChatMember).where(ChatMember.chat_id == chat_id, ChatMember.bot_id == bot_id)
            )
            bot = session.get(Bot, bot_id)
            if chat is None or member is None or bot is None:
                return
            try:
                ctx = build_context(session, state.cipher, state.settings.home, chat, member)
            except WorktreeError as exc:
                failed = post_message(
                    session, state.hub, chat, bot_id=bot_id, content="", status="streaming"
                )
                error = f"没能准备独立工作区（git worktree）：{exc}"
                self._finish(session, failed, "error", {"tools": []}, error=error)
                return
            latest = session.scalar(select(func.max(Message.id)).where(Message.chat_id == chat_id))
            history, carried = self._history(session, member, latest or 0)
            reply = post_message(
                session, state.hub, chat, bot_id=bot_id, content="", status="streaming"
            )
            run = Run(
                uuid.uuid4().hex,
                chat_id,
                bot_id,
                reply.id,
                by,
                ctx,
                source="compact",
                project_id=chat.project_id,
            )
            lane.run = run
            self._runs[run.token] = run
            self._status(session, chat_id, bot_id, "running")
            try:
                await self._execute(
                    session, bot, member, reply, run, COMPACT_PROMPT, history, carried, compact=True
                )
            finally:
                self._runs.pop(run.token, None)
                self._status(session, chat_id, bot_id, "idle")
            session.refresh(reply)
            if reply.status != "done" or not reply.content.strip():
                return
            session.refresh(member)
            member.driver_session = None
            member.driver_key = None
            member.driver_prompt = None
            member.memory_digest = None
            member.pending_ids = []
            member.context_start = reply.id - 1
            session.commit()
            if extractor := getattr(state, "memory_extractor", None):
                extractor.schedule(chat_id, immediate=True)
            user = session.get(User, by)
            who = user.display_name if user else "有人"
            post_message(
                session,
                state.hub,
                chat,
                kind="system",
                content=f"{who} 压缩了 {bot.name} 的上下文，{bot.name} 之后从上面的摘要继续",
                meta={"reset": True, "bot_id": bot.id, "compacted": reply.id},
            )

    @staticmethod
    def _attribution(
        session: Session, chat: Chat, inbound: list[Message]
    ) -> tuple[int | None, str]:
        """Resolves ``(user_id, source)`` responsible for waking the bot."""
        default_source = "group" if chat.kind == "group" else "dm"
        for msg in reversed(inbound):
            if msg.user_id is not None:
                return msg.user_id, default_source
            meta = msg.meta or {}
            if (sid := meta.get("schedule_id")) is not None:
                sched = session.get(Schedule, sid)
                return (sched.owner_id if sched else None), "schedule"
            if (mid := meta.get("meeting_id")) is not None:
                mtg = session.get(Meeting, mid)
                return (mtg.owner_id if mtg else None), "meeting"
        if chat.kind == "dm":
            human = session.scalar(
                select(ChatMember.user_id).where(
                    ChatMember.chat_id == chat.id, ChatMember.user_id.is_not(None)
                )
            )
            return human, "dm"
        return None, default_source

    @staticmethod
    def _ready(session: Session, member: ChatMember, new: list[Message]) -> list[Message]:
        """Picks the messages to hand the bot this turn.

        Bots woken together reply at the same time, so another bot's reply may
        still be streaming when this turn reads the chat. Such replies are kept
        in ``member.pending_ids`` and handed over on a later turn once done,
        instead of being skipped for good.

        Args:
            session: Database session.
            member: The bot's membership; ``pending_ids`` is updated.
            new: Messages after ``last_seen_message_id``, oldest first.

        Returns:
            Other members' text messages, oldest first.
        """
        earlier: list[Message] = []
        if member.pending_ids:
            earlier = list(
                session.scalars(
                    select(Message).where(
                        Message.id.in_(member.pending_ids), Message.id > member.context_start
                    )
                )
            )
        waiting: list[int] = []
        ready: list[Message] = []
        for msg in sorted({m.id: m for m in [*earlier, *new]}.values(), key=lambda m: m.id):
            if msg.bot_id == member.bot_id or msg.kind != "text":
                continue
            if msg.bot_id is not None:
                if msg.status == "streaming":
                    waiting.append(msg.id)
                    continue
                if not msg.content.strip() and not (msg.meta or {}).get("attachments"):
                    continue
            ready.append(msg)
        member.pending_ids = waiting
        return ready

    def _restore_session(
        self, session: Session, chat: Chat, member: ChatMember, inbound: list[Message]
    ) -> None:
        """Switches a DM bot back to the session of a quoted earlier topic.

        Every reply records the native session and topic it belongs to, so
        quoting a message from before a "new topic" resumes that conversation
        with all it knew, instead of only handing over the quoted text.

        Args:
            session: Database session.
            chat: The chat; only DMs switch.
            member: The bot's membership, updated in place.
            inbound: This turn's messages; the newest quote wins.
        """
        if chat.kind != "dm":
            return
        quote = next((q for m in reversed(inbound) if (q := (m.meta or {}).get("quote"))), None)
        quoted = session.get(Message, quote["id"]) if quote else None
        if quoted is None or quoted.chat_id != chat.id:
            return
        reply = quoted
        if quoted.bot_id != member.bot_id:
            # A user message: its topic's session is on the bot's next reply.
            reply = session.scalar(
                select(Message)
                .where(
                    Message.chat_id == chat.id,
                    Message.bot_id == member.bot_id,
                    Message.id > quoted.id,
                )
                .order_by(Message.id)
                .limit(1)
            )
        saved = ((reply.meta or {}).get("session") if reply else None) or {}
        if not saved.get("id") or saved.get("topic", 0) >= quoted.id:
            return
        if saved["id"] == member.driver_session:
            return
        member.driver_session = saved["id"]
        member.driver_key = saved.get("key")
        member.driver_prompt = saved.get("persona")
        member.memory_digest = saved.get("memory")
        member.context_start = saved["topic"]
        member.pending_ids = []
        bot = session.get(Bot, member.bot_id)
        post_message(
            session,
            self._state.hub,
            chat,
            kind="system",
            content=f"已切回引用消息所在的会话，{bot.name} 会接着那段对话继续",
            meta={"session_restored": quoted.id},
        )

    @staticmethod
    def _attachment_lines(session: Session, msg: Message) -> str:
        ids = [a["id"] for a in (msg.meta or {}).get("attachments", []) if "id" in a]
        if not ids:
            return ""
        rows = session.scalars(select(Attachment).where(Attachment.id.in_(ids)))
        return "".join(f"\n[附件 {att.filename}: {att.path}]" for att in rows)

    @classmethod
    def _quote(cls, session: Session, msg: Message) -> str:
        """Renders the message ``msg`` quotes, in full, ahead of its text."""
        quote = (msg.meta or {}).get("quote")
        quoted = session.get(Message, quote["id"]) if quote else None
        if quoted is None or quoted.chat_id != msg.chat_id:
            return ""
        body = quoted.content.strip()
        if len(body) > QUOTE_CHARS:
            body = body[:QUOTE_CHARS] + "…（引用内容过长，已截断）"
        body += cls._attachment_lines(session, quoted)
        return f"[引用 {sender_name(session, quoted)} 的消息]\n{body}\n[引用结束]\n"

    @classmethod
    def _prompt(cls, session: Session, chat: Chat, inbound: list[Message]) -> str:
        """Renders the unseen messages, newest kept in full.

        A long backlog (say a bot mentioned after a busy afternoon) is cut to
        the newest ``INBOUND_MAX`` messages within ``INBOUND_CHARS``; the rest
        are pointed at so the bot can read them with its chat-history tools.
        """
        lines: list[str] = []
        size = 0
        for msg in reversed(inbound):
            text = cls._quote(session, msg) + msg.content + cls._attachment_lines(session, msg)
            if chat.kind == "dm" and len(inbound) == 1:
                return text
            line = f"{sender_name(session, msg)}: {text}"
            if lines and (len(lines) >= INBOUND_MAX or size + len(line) > INBOUND_CHARS):
                break
            lines.append(line)
            size += len(line)
        skipped = inbound[: len(inbound) - len(lines)]
        if skipped:
            first = inbound[len(skipped)].id
            lines.append(
                f"[前面还有 {len(skipped)} 条新消息未列出（#{skipped[0].id}–#{skipped[-1].id}），"
                f"需要时用 read_chat_history（before_id={first}）或 read_message 查看]"
            )
        return "\n\n".join(reversed(lines))

    @staticmethod
    def _history(session: Session, member: ChatMember, upto: int) -> tuple[str, int]:
        """Builds the handoff of the current topic for a fresh native session.

        Lets a conversation survive a switch of engine or working directory,
        where the old native session cannot be resumed.

        Args:
            session: Database session.
            member: The bot's membership.
            upto: Newest message id before this turn's new messages.

        Returns:
            ``(text, count)``; empty when there is nothing earlier in the topic.
        """
        rows = session.scalars(
            select(Message)
            .where(
                Message.chat_id == member.chat_id,
                Message.id > member.context_start,
                Message.id <= upto,
                Message.kind == "text",
                Message.status != "streaming",
                Message.content != "",
            )
            .order_by(Message.id.desc())
            .limit(_HISTORY_SCAN)
        ).all()
        lines: list[str] = []
        size = 0
        for msg in rows:
            who = "你" if msg.bot_id == member.bot_id else sender_name(session, msg)
            content = msg.content.strip()
            line = f"{who}: {content}"
            if size + len(line) > HISTORY_CHARS:
                if not lines:
                    lines.append(f"{who}: …{content[-(HISTORY_CHARS - len(who) - 3) :]}")
                break
            lines.append(line)
            size += len(line)
        if not lines:
            return "", 0
        body = "\n\n".join(reversed(lines))
        if member.driver_session is None and any((m.meta or {}).get("compact") for m in rows):
            text = (
                "[team-bot 转交的上下文] 此前的对话已压缩：下面第一条是你自己写的交接摘要，"
                "之后是摘要以来的对话。凭它继续工作；不要重新执行其中已经处理过的请求。\n"
                f"<history>\n{body}\n</history>\n\n下面是新的消息："
            )
            return text, len(lines)
        text = (
            "[team-bot 转交的上下文] 你在接续一段已有的对话：你的模型、引擎或会话已更换，"
            "原会话无法直接延续。下面是此前的对话记录（按时间先后，较早的部分可能已省略），"
            "用来了解来龙去脉；不要重新执行其中已经处理过的请求。\n"
            f"<history>\n{body}\n</history>\n\n下面是新的消息："
        )
        return text, len(lines)

    async def _execute(
        self,
        session: Session,
        bot: Bot,
        member: ChatMember,
        reply: Message,
        run: Run,
        prompt: str,
        history: str = "",
        carried: int = 0,
        compact: bool = False,
    ) -> None:
        state = self._state
        hub = state.hub
        users = member_user_ids(session, run.chat_id)
        runlog = RunLog(state.settings.home, run.run_id)
        meta: dict = {"run_id": run.run_id, "tools": [], "started_at": _now()}
        if compact:
            meta["compact"] = True
        # Which native session and topic this reply belongs to, so quoting it
        # later can switch back to that conversation (see _restore_session).
        saved = {
            "key": run.context.driver_key,
            "persona": run.context.persona_digest,
            "memory": run.context.memory_digest,
        }
        saved["topic"] = member.context_start
        if run.context.resume:
            meta["session"] = {**saved, "id": run.context.resume}
        # Shared with send_file, which appends while the turn runs.
        meta["attachments"] = run.attachments
        harness, model, effort = bot.harness, bot.model, bot.effort
        driver = state.harnesses.get(harness)
        if driver is None:
            self._finish(session, reply, "error", meta, error=f"未知的 harness：{harness}")
            return
        ctx = run.context
        # Claude Code and CodeBuddy load skills/plugins natively; other CLIs get
        # a listing of skills and commands plus the plugins' local MCP servers.
        native = harness in NATIVE_PLUGIN_HARNESSES
        prompt_text = ctx.system_prompt
        if not native and ctx.skills_prompt:
            prompt_text = f"{prompt_text}\n\n{ctx.skills_prompt}"
        memory_changed = bool(ctx.resume and (member.memory_digest or "") != ctx.memory_digest)
        req = TurnRequest(
            prompt=prompt,
            cwd=ctx.cwd,
            system_prompt=prompt_text,
            model=model,
            effort=effort,
            resume=ctx.resume,
            env=ctx.env,
            mcp=self.mcp_factory(run) + ([] if native else ctx.plugin_mcp),
            writable_roots=ctx.writable_roots,
            plugins=ctx.plugins if native else [],
            history=history,
            persona_changed=bool(
                ctx.resume and member.driver_prompt and member.driver_prompt != ctx.persona_digest
            ),
            memory_update=ctx.memory_snapshot if memory_changed else "",
        )
        if req.persona_changed:
            meta["persona_updated"] = True
        if ctx.resume is None and member.driver_session and carried:
            # The old session belongs to another engine or directory.
            meta["handoff"] = carried
        runlog.write("request", prompt=prompt, cwd=req.cwd, harness=harness, model=model)
        approver = self.approver_factory(run)
        text = ""
        thinking = ""
        # Text written before a tool call is narration ("let me check X"), not
        # the answer: it moves into the trace so only the text after the last
        # tool call stays as the reply.
        narration = ""
        started_mono = time.monotonic()
        last_save = started_mono

        def snapshot(*, broadcast: bool = True) -> None:
            nonlocal last_save
            if thinking:
                meta["thinking"] = thinking[:_THINKING_MAX]
            self._save(session, reply, text, meta, broadcast=broadcast)
            last_save = time.monotonic()

        def finish_run(status_out: str, error: str | None = None) -> None:
            elapsed_ms = int((time.monotonic() - started_mono) * 1000)
            record_usage(
                session,
                user_id=run.trigger_user_id,
                bot_id=run.bot_id,
                chat_id=run.chat_id,
                project_id=run.project_id,
                message_id=reply.id,
                source=run.source,
                harness=harness,
                model=model,
                usage=meta.get("usage"),
                duration_ms=elapsed_ms,
                status=status_out,
            )
            self._finish(session, reply, status_out, meta, error=error, thinking=thinking)

        try:
            async for event in driver.run(req, approver, run.control):
                runlog.event(event)
                if isinstance(event, TextDelta):
                    text += event.text
                    hub.publish(
                        users,
                        {
                            "type": "message.delta",
                            "chat_id": run.chat_id,
                            "message_id": reply.id,
                            "text": event.text,
                        },
                    )
                elif isinstance(event, Thinking):
                    thinking += event.text
                    hub.publish(
                        users,
                        {
                            "type": "message.thinking",
                            "chat_id": run.chat_id,
                            "message_id": reply.id,
                            "text": event.text,
                        },
                    )
                elif isinstance(event, SessionId):
                    member.driver_session = event.value
                    member.driver_key = ctx.driver_key
                    member.driver_prompt = ctx.persona_digest
                    member.memory_digest = ctx.memory_digest
                    meta["session"] = {**saved, "id": event.value}
                    session.commit()
                elif isinstance(event, Usage):
                    usage = dict(meta.get("usage") or {})
                    for name in (
                        "context_tokens",
                        "context_window",
                        "input_tokens",
                        "output_tokens",
                        "cache_read_tokens",
                        "cache_creation_tokens",
                        "cost_usd",
                    ):
                        if (value := getattr(event, name)) is not None:
                            usage[name] = value
                    meta["usage"] = usage
                elif isinstance(event, ToolStarted):
                    tool = {
                        "id": event.id,
                        "name": event.name,
                        "summary": event.summary,
                        "ok": None,
                        "started_at": _now(),
                    }
                    if event.parent:
                        tool["parent"] = event.parent
                    if text.strip():
                        narration = text.strip()
                        tool["before"] = narration[:_THINKING_MAX]
                    text = ""
                    if event.input and not _private(event.name):
                        tool["input"] = _preview(event.input)
                    meta["tools"].append(tool)
                    snapshot()
                    continue
                elif isinstance(event, ToolFinished):
                    for tool in meta["tools"]:
                        if tool["id"] == event.id:
                            tool["ok"] = event.ok
                            tool["finished_at"] = _now()
                            if event.output and not _private(tool["name"]):
                                tool["output"] = _preview(event.output)
                    snapshot()
                    continue
                elif isinstance(event, TurnDone):
                    reply.content = text if text.strip() else (narration or event.text)
                    finish_run("done")
                    if not compact and (extractor := getattr(state, "memory_extractor", None)):
                        extractor.schedule(run.chat_id)
                    return
                elif isinstance(event, TurnError):
                    reply.content = text
                    status = "interrupted" if event.interrupted else "error"
                    finish_run(status, error=event.message)
                    return
                if time.monotonic() - last_save >= SAVE_EVERY:
                    # Connected clients already receive message.delta and
                    # message.thinking live; periodic snapshots only persist
                    # progress to SQLite for reloads without flooding WS frames.
                    snapshot(broadcast=False)
            reply.content = text
            finish_run("done")
            if not compact and (extractor := getattr(state, "memory_extractor", None)):
                extractor.schedule(run.chat_id)
        except Exception as exc:
            log.exception("driver crashed")
            runlog.write("crash", error=repr(exc))
            reply.content = text
            finish_run("error", error=str(exc) or type(exc).__name__)

    def _save(
        self,
        session: Session,
        reply: Message,
        text: str,
        meta: dict,
        *,
        broadcast: bool = True,
    ) -> None:
        reply.content = text
        saved = {**meta, "tools": [dict(t) for t in meta["tools"]]}
        files = saved.pop("attachments", None)
        if files:
            saved["attachments"] = [dict(f) for f in files]
        reply.meta = saved
        session.commit()
        if broadcast:
            broadcast_update(session, self._state.hub, reply)

    def _finish(
        self,
        session: Session,
        reply: Message,
        status: str,
        meta: dict,
        error: str | None = None,
        thinking: str = "",
    ) -> None:
        reply.status = status
        meta = {**meta, "finished_at": _now()}
        if thinking:
            meta["thinking"] = thinking[:_THINKING_MAX]
        if error and status == "error":
            meta["error"] = error
        # The finished reply is the chat's latest activity, so it sorts first.
        chat = session.get(Chat, reply.chat_id)
        if chat is not None:
            chat.updated_at = datetime.now(UTC)
        self._save(session, reply, reply.content, meta)
