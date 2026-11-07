"""Runs bot turns in chats: one lane per (chat, bot), streamed through the hub.

Messages that arrive while a bot is busy are batched into its next turn, so a
bot always sees everything said since it last spoke.
"""

import asyncio
import logging
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.chats.context import TurnContext, build_context
from team_bot.chats.service import broadcast_update, member_user_ids, post_message, sender_name
from team_bot.harness.base import (
    Approver,
    McpServerSpec,
    SessionId,
    TextDelta,
    ToolFinished,
    ToolRequest,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
)
from team_bot.harness.runlog import RunLog
from team_bot.instance.settings import get_setting
from team_bot.models import Attachment, Bot, Chat, ChatMember, Message

log = logging.getLogger(__name__)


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
    """

    run_id: str
    chat_id: int
    bot_id: int
    message_id: int
    trigger_user_id: int | None
    context: TurnContext
    control: TurnControl = field(default_factory=TurnControl)
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))


async def _allow_all(_: ToolRequest) -> bool:
    return True


@dataclass
class _Lane:
    pending: bool = False
    task: asyncio.Task | None = None
    run: Run | None = None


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
        self.approver_factory: Callable[[Run], Approver] = lambda run: _allow_all
        self.mcp_factory: Callable[[Run], list[McpServerSpec]] = lambda run: []

    def run_for_token(self, token: str) -> Run | None:
        """Returns the in-progress turn owning an MCP run token."""
        return self._runs.get(token) if token else None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Sets the loop turns run on."""
        self._loop = loop

    def submit(self, chat_id: int, bot_id: int) -> None:
        """Schedules a turn for the bot; safe to call from any thread."""
        if self._loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._submit(chat_id, bot_id)
        else:
            self._loop.call_soon_threadsafe(self._submit, chat_id, bot_id)

    def interrupt(self, chat_id: int, bot_id: int | None = None) -> None:
        """Stops the running turn(s) in a chat and drops queued work."""
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._interrupt, chat_id, bot_id)

    def busy_bots(self, chat_id: int) -> list[int]:
        """Bots currently taking a turn in the chat."""
        return [b for (c, b), lane in self._lanes.items() if c == chat_id and lane.run]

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

    def _submit(self, chat_id: int, bot_id: int) -> None:
        lane = self._lanes.setdefault((chat_id, bot_id), _Lane())
        lane.pending = True
        if lane.task is None or lane.task.done():
            lane.task = asyncio.create_task(self._work(chat_id, bot_id, lane))

    def _interrupt(self, chat_id: int, bot_id: int | None) -> None:
        for (c, b), lane in self._lanes.items():
            if c == chat_id and (bot_id is None or b == bot_id):
                lane.pending = False
                if lane.run:
                    lane.run.control.interrupt()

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
        state = self._state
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
            inbound = [m for m in new if m.bot_id != bot_id and m.kind == "text"]
            if not inbound:
                session.commit()
                return
            prompt = self._prompt(session, chat, inbound)
            ctx = build_context(session, state.cipher, state.settings.home, chat, member)
            reply = post_message(
                session, state.hub, chat, bot_id=bot_id, content="", status="streaming"
            )
            trigger = next((m.user_id for m in reversed(inbound) if m.user_id), None)
            run = Run(uuid.uuid4().hex, chat_id, bot_id, reply.id, trigger, ctx)
            lane.run = run
            self._runs[run.token] = run
            self._status(session, chat_id, bot_id, "running")
            try:
                await self._execute(session, bot, member, reply, run, prompt)
            finally:
                self._runs.pop(run.token, None)
                self._status(session, chat_id, bot_id, "idle")

    @staticmethod
    def _prompt(session: Session, chat: Chat, inbound: list[Message]) -> str:
        lines = []
        for msg in inbound:
            text = msg.content
            ids = [a["id"] for a in (msg.meta or {}).get("attachments", []) if "id" in a]
            for att in session.scalars(select(Attachment).where(Attachment.id.in_(ids))):
                text += f"\n[附件 {att.filename}: {att.path}]"
            if chat.kind == "dm" and len(inbound) == 1:
                return text
            lines.append(f"{sender_name(session, msg)}: {text}")
        return "\n\n".join(lines)

    async def _execute(
        self,
        session: Session,
        bot: Bot,
        member: ChatMember,
        reply: Message,
        run: Run,
        prompt: str,
    ) -> None:
        state = self._state
        hub = state.hub
        users = member_user_ids(session, run.chat_id)
        runlog = RunLog(state.settings.home, run.run_id)
        meta: dict = {"run_id": run.run_id, "tools": []}
        harness, model, effort = bot.harness, bot.model, bot.effort
        if bot.system_kind:
            # Preset bots run on whatever the admin configured for tool calls.
            harness = get_setting(session, state.cipher, state.settings, "tool_harness") or harness
            model = get_setting(session, state.cipher, state.settings, "tool_model")
            effort = None
        driver = state.harnesses.get(harness)
        if driver is None:
            self._finish(session, reply, "error", meta, error=f"未知的 harness：{harness}")
            return
        ctx = run.context
        # Claude Code loads skills/plugins natively; other CLIs get a listing.
        native = harness == "claude"
        prompt_text = ctx.system_prompt
        if not native and ctx.skills_prompt:
            prompt_text = f"{prompt_text}\n\n{ctx.skills_prompt}"
        req = TurnRequest(
            prompt=prompt,
            cwd=ctx.cwd,
            system_prompt=prompt_text,
            model=model,
            effort=effort,
            resume=ctx.resume,
            env=ctx.env,
            mcp=self.mcp_factory(run),
            writable_roots=ctx.writable_roots,
            plugins=ctx.plugins if native else [],
        )
        runlog.write("request", prompt=prompt, cwd=req.cwd, harness=harness, model=model)
        approver = self.approver_factory(run)
        text = ""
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
                elif isinstance(event, SessionId):
                    member.driver_session = event.value
                    member.driver_key = ctx.driver_key
                    session.commit()
                elif isinstance(event, ToolStarted):
                    meta["tools"].append(
                        {"id": event.id, "name": event.name, "summary": event.summary, "ok": None}
                    )
                    self._save(session, reply, text, meta)
                elif isinstance(event, ToolFinished):
                    for tool in meta["tools"]:
                        if tool["id"] == event.id:
                            tool["ok"] = event.ok
                    self._save(session, reply, text, meta)
                elif isinstance(event, TurnDone):
                    reply.content = text or event.text
                    self._finish(session, reply, "done", meta)
                    return
                elif isinstance(event, TurnError):
                    reply.content = text
                    status = "interrupted" if event.interrupted else "error"
                    self._finish(session, reply, status, meta, error=event.message)
                    return
            reply.content = text
            self._finish(session, reply, "done", meta)
        except Exception as exc:
            log.exception("driver crashed")
            runlog.write("crash", error=repr(exc))
            reply.content = text
            self._finish(session, reply, "error", meta, error=str(exc) or type(exc).__name__)

    def _save(self, session: Session, reply: Message, text: str, meta: dict) -> None:
        reply.content = text
        reply.meta = {**meta, "tools": [dict(t) for t in meta["tools"]]}
        session.commit()
        broadcast_update(session, self._state.hub, reply)

    def _finish(
        self, session: Session, reply: Message, status: str, meta: dict, error: str | None = None
    ) -> None:
        reply.status = status
        if error and status == "error":
            meta = {**meta, "error": error}
        self._save(session, reply, reply.content, meta)
