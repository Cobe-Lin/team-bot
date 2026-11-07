"""Server-side implementations of the team-bot MCP tools.

Bots reach these through ``python -m team_bot.mcp_proxy``, which forwards each
call to ``POST /api/internal/mcp/{tool}`` with the turn's run token. Dangerous
tools ask the permission broker themselves, so approval does not depend on
whether the agent CLI routes MCP calls through its permission hook.
"""

import asyncio
import re
import sys
from collections.abc import Awaitable, Callable
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import or_, select

from team_bot.bots.service import get_smtp
from team_bot.chats.service import post_message
from team_bot.danger.broker import TEAM_BOT_MCP, audit
from team_bot.envvars.service import decrypt_value
from team_bot.harness.base import McpServerSpec, ToolRequest
from team_bot.mailer import Mail, Mailer, SmtpMailer
from team_bot.models import Bot, Chat, ChatMember, EnvVar, Spec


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


def _post_draft(state, run, draft_type: str, data: dict, spec_id: int | None = None) -> None:
    meta = {"draft_type": draft_type, "status": "pending", "data": data}
    if spec_id is not None:
        meta["spec_id"] = spec_id
    title = data.get("name") or data.get("title") or ""
    with state.session_factory() as session:
        chat = session.get(Chat, run.chat_id)
        post_message(
            session, state.hub, chat, kind="draft", bot_id=run.bot_id, content=title, meta=meta
        )


@tool("draft_bot")
async def draft_bot(state, run, args: dict) -> str:
    """Posts a bot draft card; the bot is created when a human confirms it."""
    from team_bot.drafts.routes import BotDraft

    try:
        draft = BotDraft.model_validate(args)
    except ValidationError as exc:
        raise ToolError(f"草稿字段无效：{exc.errors()[0]['msg']}") from exc
    if state.harnesses.get(draft.harness) is None:
        raise ToolError(f"不支持的 harness：{draft.harness}")
    _post_draft(state, run, "bot", draft.model_dump())
    return _DRAFT_REPLY


@tool("draft_spec")
async def draft_spec(state, run, args: dict) -> str:
    """Posts a spec draft card, for a new spec or an update of ``spec_id``."""
    from team_bot.drafts.routes import SpecDraft

    spec_id = args.get("spec_id")
    try:
        draft = SpecDraft.model_validate({k: v for k, v in args.items() if k != "spec_id"})
    except ValidationError as exc:
        raise ToolError(f"草稿字段无效：{exc.errors()[0]['msg']}") from exc
    if spec_id is not None:
        with state.session_factory() as session:
            spec = session.get(Spec, int(spec_id))
            if spec is None or spec.preset_key or spec.owner_id != run.trigger_user_id:
                raise ToolError("只能修改发起人自己的规范，请改为新建")
    _post_draft(state, run, "spec", draft.model_dump(), int(spec_id) if spec_id else None)
    return _DRAFT_REPLY


@tool("list_specs")
async def list_specs(state, run, args: dict) -> str:
    """Lists specs readable by the human who started the turn."""
    with state.session_factory() as session:
        visible = Spec.visibility == "public"
        if run.trigger_user_id is not None:
            visible = or_(visible, Spec.owner_id == run.trigger_user_id)
        specs = session.scalars(select(Spec).where(visible).order_by(Spec.id))
        lines = [
            f"- id={s.id} [{s.category}] {s.title}"
            + (f"：{s.description}" if s.description else "")
            + ("（发起人自己的）" if s.owner_id == run.trigger_user_id else "")
            for s in specs
        ]
    return "\n".join(lines) if lines else "暂无可用规范"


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
