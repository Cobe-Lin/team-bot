"""Server-side implementations of the team-bot MCP tools.

Bots reach these through ``python -m team_bot.mcp_proxy``, which forwards each
call to ``POST /api/internal/mcp/{tool}`` with the turn's run token. Dangerous
tools ask the permission broker themselves, so approval does not depend on
whether the agent CLI routes MCP calls through its permission hook.
"""

import sys
from collections.abc import Awaitable, Callable

from sqlalchemy import select

from team_bot.danger.broker import TEAM_BOT_MCP, audit
from team_bot.envvars.service import decrypt_value
from team_bot.harness.base import McpServerSpec, ToolRequest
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
