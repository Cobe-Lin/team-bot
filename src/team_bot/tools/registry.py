"""Server-side implementations of the team-bot MCP tools.

Bots reach these through ``python -m team_bot.mcp_proxy``, which forwards each
call to ``POST /api/internal/mcp/{tool}`` with the turn's run token. Dangerous
tools ask the permission broker themselves, so approval does not depend on
whether the agent CLI routes MCP calls through its permission hook.
"""

import asyncio
import mimetypes
import re
import shutil
import sys
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import or_, select

from team_bot.bots.service import get_smtp
from team_bot.chats.service import post_message
from team_bot.danger.broker import TEAM_BOT_MCP, audit
from team_bot.envvars.service import decrypt_value
from team_bot.harness.base import McpServerSpec, ToolRequest
from team_bot.mailer import Mail, Mailer, SmtpMailer
from team_bot.models import Attachment, Bot, Chat, ChatMember, EnvVar, Extension, User


class ToolError(Exception):
    """A tool failure reported back to the agent as text."""


Handler = Callable[..., Awaitable[str]]
TOOLS: dict[str, Handler] = {}


def tool(name: str) -> Callable[[Handler], Handler]:
    """Registers a tool handler ``(state, run, args) -> str``."""

    def register(fn: Handler) -> Handler:
        TOOLS[name] = fn
        return fn

    return register


async def call_tool(state, run, name: str, args: dict) -> str:
    """Runs a tool for a turn.

    Raises:
        ToolError: Unknown tool, refused approval or bad arguments.
    """
    handler = TOOLS.get(name)
    if handler is None:
        raise ToolError(f"未知工具：{name}")
    return await handler(state, run, args)


async def ask(state, run, name: str, args: dict, summary: str) -> None:
    """Routes a tool call through the broker; raises if a human denies it."""
    req = ToolRequest(f"mcp__{TEAM_BOT_MCP}__{name}", "mcp", args, summary=summary)
    if not await state.broker.check(run, req):
        raise ToolError("操作未获批准")


def mcp_specs(state, run) -> list[McpServerSpec]:
    """The MCP server attached to every turn."""
    return [
        McpServerSpec(
            TEAM_BOT_MCP,
            sys.executable,
            ["-m", "team_bot.mcp_proxy"],
            env={"TEAM_BOT_URL": state.settings.internal_url, "TEAM_BOT_RUN_TOKEN": run.token},
        )
    ]


@tool("get_secret")
async def get_secret(state, run, args: dict) -> str:
    """Returns a sensitive env var bound to the bot, after approval."""
    name = str(args.get("name", "")).strip()
    if name not in run.context.secret_names:
        raise ToolError(f"没有绑定名为 {name} 的敏感变量")
    await ask(state, run, "get_secret", {"name": name}, f"读取敏感变量 {name}")
    with state.session_factory() as session:
        bot = session.get(Bot, run.bot_id)
        member = session.scalar(
            select(ChatMember).where(
                ChatMember.chat_id == run.chat_id, ChatMember.bot_id == run.bot_id
            )
        )
        ids = [*bot.env_var_ids, *((member.env_var_ids if member else None) or [])]
        var = session.scalar(
            select(EnvVar).where(EnvVar.id.in_(ids), EnvVar.name == name, EnvVar.sensitive)
        )
        if var is None:
            raise ToolError(f"没有绑定名为 {name} 的敏感变量")
        audit(session, "secret.read", bot_id=run.bot_id, chat_id=run.chat_id, name=name)
        session.commit()
        return decrypt_value(state.cipher, var)


#: Largest file a bot may send, matching the user upload limit.
SEND_FILE_MAX = 50 * 1024 * 1024
#: Files one reply may carry.
SEND_FILE_PER_REPLY = 10


def _workspace_file(run, raw: str) -> Path:
    """Resolves ``raw`` to a file inside the turn's working directories.

    Raises:
        ToolError: Outside the workspace, missing, or too large.
    """
    roots = [Path(r).resolve() for r in (run.context.cwd, *run.context.writable_roots)]
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(run.context.cwd) / path
    path = path.resolve()
    if not any(path.is_relative_to(root) for root in roots):
        raise ToolError("只能发送工作目录里的文件")
    if not path.is_file():
        raise ToolError(f"文件不存在：{raw}")
    if path.stat().st_size > SEND_FILE_MAX:
        raise ToolError("文件超过 50MB，无法发送")
    return path


@tool("send_file")
async def send_file(state, run, args: dict) -> str:
    """Attaches a workspace file to the bot's current reply."""
    raw = str(args.get("path", "")).strip()
    if not raw:
        raise ToolError("缺少文件路径")
    if len(run.attachments) >= SEND_FILE_PER_REPLY:
        raise ToolError(f"一条回复最多发送 {SEND_FILE_PER_REPLY} 个文件")
    src = _workspace_file(run, raw)
    name = Path(str(args.get("filename") or "").strip() or src.name).name[:200] or "file"
    folder = state.settings.home / "uploads" / f"chat-{run.chat_id}"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{uuid.uuid4().hex[:12]}-{name}"
    await asyncio.to_thread(shutil.copyfile, src, dest)
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with state.session_factory() as session:
        att = Attachment(
            chat_id=run.chat_id,
            uploader_id=None,
            message_id=run.message_id,
            filename=name,
            path=str(dest),
            size=dest.stat().st_size,
            content_type=content_type,
        )
        session.add(att)
        session.commit()
        info = {"id": att.id, "filename": name, "size": att.size, "content_type": content_type}
    run.attachments.append(info)
    return f"已发送 {name}，它会显示在你这条回复里，不必再贴路径。"


_EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")


def _bot_mailer(state, bot: Bot) -> tuple[Mailer, str | None]:
    """Returns the bot's own SMTP mailer, else the instance mailer with its name."""
    smtp = get_smtp(state.cipher, bot)
    if smtp and smtp.get("host"):
        mailer = SmtpMailer(
            host=smtp["host"],
            port=int(smtp.get("port") or 587),
            sender=bot.email or smtp.get("user") or f"{bot.name}@{smtp['host']}",
            user=smtp.get("user") or None,
            password=smtp.get("password") or None,
            starttls=bool(smtp.get("starttls", True)),
            use_ssl=bool(smtp.get("ssl", False)),
        )
        return mailer, bot.name
    return state.mailer, bot.name


@tool("send_email")
async def send_email(state, run, args: dict) -> str:
    """Sends a plain-text email as the bot, after approval."""
    raw = args.get("to") or []
    to = [str(x).strip() for x in ([raw] if isinstance(raw, str) else raw) if str(x).strip()]
    subject = str(args.get("subject", "")).strip()
    body = str(args.get("body", ""))
    if not to or len(to) > 20 or not all(_EMAIL_RE.match(x) for x in to):
        raise ToolError("收件人地址无效")
    if not subject:
        raise ToolError("缺少邮件主题")
    await ask(
        state,
        run,
        "send_email",
        {"to": to, "subject": subject},
        f"发邮件给 {', '.join(to)}，主题「{subject}」",
    )
    with state.session_factory() as session:
        bot = session.get(Bot, run.bot_id)
        mailer, sender_name = _bot_mailer(state, bot)
    try:
        for address in to:
            mail = Mail(to=address, subject=subject, body=body, sender_name=sender_name)
            await asyncio.to_thread(mailer.send, mail)
    except Exception as exc:  # noqa: BLE001 - reported to the agent
        raise ToolError(f"邮件发送失败：{exc}") from exc
    with state.session_factory() as session:
        audit(session, "email.sent", bot_id=run.bot_id, chat_id=run.chat_id, to=to, subject=subject)
        session.commit()
    return f"已发送邮件给 {', '.join(to)}"


_DRAFT_REPLY = "已生成草稿卡片，等待用户在卡片上确认"


def _post_draft(state, run, draft_type: str, data: dict) -> None:
    meta = {"draft_type": draft_type, "status": "pending", "data": data}
    title = data.get("name") or data.get("title") or ""
    with state.session_factory() as session:
        chat = session.get(Chat, run.chat_id)
        post_message(
            session, state.hub, chat, kind="draft", bot_id=run.bot_id, content=title, meta=meta
        )


def _editable_bot(session, run, bot_id: int) -> Bot:
    """The bot ``bot_id`` if the human who started the turn may edit it."""
    from team_bot.bots.routes import can_edit_bot

    user = session.get(User, run.trigger_user_id) if run.trigger_user_id else None
    bot = session.get(Bot, bot_id)
    if user is None or bot is None or not can_edit_bot(bot, user):
        raise ToolError(f"没有找到发起人可以修改的 bot：id={bot_id}")
    return bot


def _post_bot_draft(state, run, args: dict) -> str:
    from team_bot.drafts.routes import BotDraft

    if args.get("bot_id") is not None:
        # Unset name or persona keep the bot's current values.
        with state.session_factory() as session:
            bot = _editable_bot(session, run, int(args["bot_id"]))
            target = bot.name
            args = {"name": bot.name, "description": bot.description} | {
                k: v for k, v in args.items() if v is not None
            }
    try:
        draft = BotDraft.model_validate(args)
    except ValidationError as exc:
        raise ToolError(f"草稿字段无效：{exc.errors()[0]['msg']}") from exc
    if draft.harness and state.harnesses.get(draft.harness) is None:
        raise ToolError(f"不支持的 harness：{draft.harness}")
    data = draft.model_dump()
    if draft.bot_id is not None:
        data["target_name"] = target
    _post_draft(state, run, "bot", data)
    return _DRAFT_REPLY


@tool("draft_bot")
async def draft_bot(state, run, args: dict) -> str:
    """Posts a bot draft card; the bot is created (or, with ``bot_id``, updated) on confirm."""
    return _post_bot_draft(state, run, args)


@tool("update_bot")
async def update_bot(state, run, args: dict) -> str:
    """Posts a card that updates an existing bot in place once a human confirms it."""
    if args.get("bot_id") is None:
        raise ToolError("需要 bot_id：先用 list_my_bots 找到要修改的 bot")
    return _post_bot_draft(state, run, args)


@tool("list_my_bots")
async def list_my_bots(state, run, args: dict) -> str:
    """Lists the bots the human who started the turn may edit."""
    from team_bot.bots.routes import can_edit_bot

    with state.session_factory() as session:
        user = session.get(User, run.trigger_user_id) if run.trigger_user_id else None
        if user is None:
            return "当前对话没有发起人，无法列出 bot"
        bots = [
            b
            for b in session.scalars(select(Bot).order_by(Bot.id))
            if b.id != run.bot_id and can_edit_bot(b, user)
        ]
        lines = [
            f"- id={b.id} {b.name}（{b.harness}{' · ' + b.model if b.model else ''}）"
            + (f"：{b.description[:80].replace(chr(10), ' ')}" if b.description else "")
            for b in bots
        ]
    return "\n".join(lines) if lines else "发起人还没有可以修改的 bot"


@tool("get_bot")
async def get_bot(state, run, args: dict) -> str:
    """Returns the full configuration of a bot the requester may edit."""
    try:
        bot_id = int(args["bot_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ToolError("需要 bot_id") from exc
    with state.session_factory() as session:
        bot = _editable_bot(session, run, bot_id)
        mounted = [session.get(Extension, i) for i in bot.extension_ids]
        exts = ", ".join(f"id={e.id} {e.name}" for e in mounted if e) or "无"
        return "\n".join(
            [
                f"id: {bot.id}",
                f"name: {bot.name}",
                f"harness: {bot.harness}",
                f"model: {bot.model or '默认'}",
                f"effort: {bot.effort or '默认'}",
                f"extensions: {exts}",
                "系统 bot：只能改名称、人设、挂载项、harness、模型和推理强度"
                if bot.system_kind
                else "",
                "description:",
                bot.description or "（空）",
            ]
        )


@tool("list_extensions")
async def list_extensions(state, run, args: dict) -> str:
    """Lists skills and plugins the human who started the turn can mount."""
    with state.session_factory() as session:
        visible = Extension.visibility == "public"
        if run.trigger_user_id is not None:
            visible = or_(visible, Extension.owner_id == run.trigger_user_id)
        exts = session.scalars(select(Extension).where(visible).order_by(Extension.id))
        lines = [
            f"- id={e.id} [{'插件' if e.kind == 'plugin' else 'Skill'}] {e.name}"
            + (f"：{e.description[:200]}" if e.description else "")
            + ("（发起人自己的）" if e.owner_id == run.trigger_user_id else "")
            for e in exts
        ]
    return "\n".join(lines) if lines else "暂无可用的 Skill 或插件"


def _schedule_line(schedule, owner_name: str) -> str:
    from team_bot.schedules.service import next_run

    upcoming = next_run(schedule.cron, schedule.timezone) if schedule.enabled else None
    when = (
        upcoming.astimezone(_zone(schedule.timezone)).strftime("%m-%d %H:%M")
        if upcoming
        else "已暂停"
    )
    return (
        f"- id={schedule.id}「{schedule.description or schedule.instruction}」"
        f" cron={schedule.cron} {schedule.timezone}，下次 {when}，由 {owner_name} 指派"
    )


def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


@tool("create_schedule")
async def create_schedule(state, run, args: dict) -> str:
    """Schedules this bot to run an instruction in the current chat on a cron.

    The human who sent the triggering message becomes the assigner.
    """
    from team_bot.models import Schedule, User
    from team_bot.schedules.service import make_trigger, next_run

    if run.trigger_user_id is None:
        raise ToolError("只能在有人发起的对话中创建定时任务")
    cron = str(args.get("cron", "")).strip()
    timezone = str(args.get("timezone") or "Asia/Shanghai").strip()
    instruction = str(args.get("instruction", "")).strip()
    description = str(args.get("description", "")).strip()[:2000]
    if not instruction or len(instruction) > 8000:
        raise ToolError("缺少指令，或指令过长")
    try:
        make_trigger(cron, timezone)
    except ValueError as exc:
        raise ToolError(f"cron 或时区无效：{exc}") from exc
    with state.session_factory() as session:
        chat = session.get(Chat, run.chat_id)
        bot = session.get(Bot, run.bot_id)
        owner = session.get(User, run.trigger_user_id)
        schedule = Schedule(
            owner_id=owner.id,
            bot_id=bot.id,
            chat_id=chat.id,
            project_id=chat.project_id,
            description=description or instruction[:200],
            cron=cron,
            timezone=timezone,
            instruction=instruction,
        )
        session.add(schedule)
        session.commit()
        state.scheduler.sync(schedule)
        upcoming = next_run(cron, timezone)
        when = upcoming.astimezone(_zone(timezone)).strftime("%Y-%m-%d %H:%M") if upcoming else "—"
        post_message(
            session,
            state.hub,
            chat,
            kind="system",
            content=(
                f"{owner.display_name} 给 {bot.name} 安排了定时任务「{schedule.description}」"
                f"（{cron}，{timezone}），下次 {when}，结果发到本会话"
            ),
            meta={"schedule_id": schedule.id},
        )
        audit(
            session,
            "schedule.created",
            actor_id=owner.id,
            bot_id=bot.id,
            chat_id=chat.id,
            schedule_id=schedule.id,
        )
        session.commit()
        return f"已创建定时任务 id={schedule.id}，下次运行 {when}（{timezone}）"


@tool("list_schedules")
async def list_schedules(state, run, args: dict) -> str:
    """Lists this bot's scheduled tasks that deliver to the current chat."""
    from team_bot.models import Schedule, User

    with state.session_factory() as session:
        rows = session.scalars(
            select(Schedule)
            .where(Schedule.bot_id == run.bot_id, Schedule.chat_id == run.chat_id)
            .order_by(Schedule.id)
        ).all()
        lines = [
            _schedule_line(s, getattr(session.get(User, s.owner_id), "display_name", ""))
            for s in rows
        ]
    return "\n".join(lines) if lines else "本会话里你还没有定时任务"


@tool("cancel_schedule")
async def cancel_schedule(state, run, args: dict) -> str:
    """Deletes one of this bot's tasks in the current chat; only its assigner may."""
    from team_bot.models import Schedule

    try:
        schedule_id = int(args.get("schedule_id"))
    except (TypeError, ValueError) as exc:
        raise ToolError("schedule_id 无效") from exc
    with state.session_factory() as session:
        schedule = session.get(Schedule, schedule_id)
        if schedule is None or schedule.bot_id != run.bot_id or schedule.chat_id != run.chat_id:
            raise ToolError("本会话里没有这个定时任务")
        if schedule.owner_id != run.trigger_user_id:
            raise ToolError("只有指派这个任务的人才能取消它")
        label = schedule.description or schedule.instruction
        session.delete(schedule)
        chat = session.get(Chat, run.chat_id)
        post_message(session, state.hub, chat, kind="system", content=f"定时任务「{label}」已取消")
        audit(
            session,
            "schedule.deleted",
            actor_id=run.trigger_user_id,
            bot_id=run.bot_id,
            chat_id=run.chat_id,
            schedule_id=schedule_id,
        )
        session.commit()
    state.scheduler.remove(schedule_id)
    return f"已取消定时任务 id={schedule_id}"
