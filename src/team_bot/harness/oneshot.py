"""Background work on the 后台助手 system bot's runtime."""

import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.accounts.service import account_env, account_for
from team_bot.bots.presets import TOOL_KIND
from team_bot.crypto import Cipher
from team_bot.harness.base import (
    TextDelta,
    ToolRequest,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
)
from team_bot.models import Bot
from team_bot.usage.service import record_usage


class OneShotError(Exception):
    """The tool harness is missing or the turn failed."""


@dataclass
class ToolRuntime:
    """How background work runs: the 后台助手's harness, model and account.

    Attributes:
        harness: Harness name.
        model: Model id, or ``None`` for the CLI default.
        effort: Reasoning effort, or ``None`` for the default.
        env: The run account's environment (its own choice, else the
            harness default; empty means the server login).
        bot_id: Database id of the 后台助手 system bot, if loaded.
    """

    harness: str
    model: str | None = None
    effort: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    bot_id: int | None = None


def tool_runtime(session: Session, cipher: Cipher, home: Path) -> ToolRuntime:
    """Reads the 后台助手 system bot's runtime.

    Raises:
        OneShotError: The bot has not been seeded.
    """
    bot = session.scalar(select(Bot).where(Bot.system_kind == TOOL_KIND))
    if bot is None:
        raise OneShotError("后台助手还没有初始化")
    account = account_for(session, bot)
    env = account_env(cipher, home, account) if account else {}
    return ToolRuntime(bot.harness, bot.model, bot.effort, env, bot_id=bot.id)


async def _deny(req: ToolRequest) -> bool:
    return False


async def complete(
    state,
    prompt: str,
    system_prompt: str = "",
    *,
    user_id: int | None = None,
    chat_id: int | None = None,
    project_id: int | None = None,
    source: str = "oneshot",
) -> str:
    """Runs a single tool-free turn and returns the reply text.

    Uses the 后台助手's runtime. All tool calls are denied and the agent
    runs in an empty temporary directory.

    Args:
        state: Application state.
        prompt: The user prompt.
        system_prompt: Extra instructions for the agent.
        user_id: Optional team member attributed to this background call.
        chat_id: Optional chat associated with this call.
        project_id: Optional project associated with this call.
        source: Usage category tag (e.g. ``memory_extract``, ``schedule_parse``).

    Raises:
        OneShotError: If the harness is unknown or the turn fails.
    """
    with state.session_factory() as session:
        rt = tool_runtime(session, state.cipher, state.settings.home)
    driver = state.harnesses.get(rt.harness)
    if driver is None:
        raise OneShotError(f"后台助手的 Harness {rt.harness} 不可用")
    parts: list[str] = []
    usage: dict = {}
    started = time.monotonic()
    status_out = "done"
    try:
        with tempfile.TemporaryDirectory(prefix="team-bot-oneshot-") as cwd:
            req = TurnRequest(
                prompt=prompt,
                cwd=cwd,
                system_prompt=system_prompt,
                model=rt.model,
                effort=rt.effort,
                env=rt.env,
            )
            async for event in driver.run(req, _deny, TurnControl()):
                if isinstance(event, TextDelta):
                    parts.append(event.text)
                elif isinstance(event, Usage):
                    for name in (
                        "context_tokens",
                        "context_window",
                        "input_tokens",
                        "output_tokens",
                        "cache_read_tokens",
                        "cache_creation_tokens",
                        "cost_usd",
                    ):
                        if (val := getattr(event, name)) is not None:
                            usage[name] = val
                elif isinstance(event, TurnDone):
                    return event.text or "".join(parts)
                elif isinstance(event, TurnError):
                    status_out = "interrupted" if event.interrupted else "error"
                    raise OneShotError(event.message)
        return "".join(parts)
    finally:
        elapsed = int((time.monotonic() - started) * 1000)
        with state.session_factory() as session:
            record_usage(
                session,
                user_id=user_id,
                bot_id=rt.bot_id,
                chat_id=chat_id,
                project_id=project_id,
                source=source,
                harness=rt.harness,
                model=rt.model,
                usage=usage,
                duration_ms=elapsed,
                status=status_out,
            )
            session.commit()
