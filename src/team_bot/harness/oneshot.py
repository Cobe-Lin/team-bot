"""Background work on the 后台助手 system bot's runtime."""

import tempfile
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
)
from team_bot.models import Bot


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
    """

    harness: str
    model: str | None = None
    effort: str | None = None
    env: dict[str, str] = field(default_factory=dict)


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
    return ToolRuntime(bot.harness, bot.model, bot.effort, env)


async def _deny(req: ToolRequest) -> bool:
    return False


async def complete(state, prompt: str, system_prompt: str = "") -> str:
    """Runs a single tool-free turn and returns the reply text.

    Uses the 后台助手's runtime. All tool calls are denied and the agent
    runs in an empty temporary directory.

    Args:
        state: Application state.
        prompt: The user prompt.
        system_prompt: Extra instructions for the agent.

    Raises:
        OneShotError: If the harness is unknown or the turn fails.
    """
    with state.session_factory() as session:
        rt = tool_runtime(session, state.cipher, state.settings.home)
    driver = state.harnesses.get(rt.harness)
    if driver is None:
        raise OneShotError(f"后台助手的 Harness {rt.harness} 不可用")
    parts: list[str] = []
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
            elif isinstance(event, TurnDone):
                return event.text or "".join(parts)
            elif isinstance(event, TurnError):
                raise OneShotError(event.message)
    return "".join(parts)
