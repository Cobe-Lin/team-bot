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

from sqlalchemy import select

from team_bot.bots.service import get_smtp
from team_bot.danger.broker import TEAM_BOT_MCP, audit
from team_bot.envvars.service import decrypt_value
from team_bot.harness.base import McpServerSpec, ToolRequest
from team_bot.mailer import Mail, Mailer, SmtpMailer
from team_bot.models import Bot, ChatMember, EnvVar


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
