"""One-off completions from the instance's tool harness and model."""

import tempfile

from team_bot.accounts.service import default_env
from team_bot.harness.base import (
    TextDelta,
    ToolRequest,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
)
from team_bot.instance.settings import get_setting


class OneShotError(Exception):
    """The tool harness is missing or the turn failed."""


async def _deny(req: ToolRequest) -> bool:
    return False


async def complete(state, prompt: str, system_prompt: str = "") -> str:
    """Runs a single tool-free turn and returns the reply text.

    Uses the ``tool_harness``/``tool_model`` instance settings. All tool calls
    are denied and the agent runs in an empty temporary directory.

    Args:
        state: Application state.
        prompt: The user prompt.
        system_prompt: Extra instructions for the agent.

    Raises:
        OneShotError: If the harness is unknown or the turn fails.
    """
    with state.session_factory() as session:
        name = get_setting(session, state.cipher, state.settings, "tool_harness")
        model = get_setting(session, state.cipher, state.settings, "tool_model")
        env = default_env(session, state.cipher, state.settings.home, name or "")
    driver = state.harnesses.get(name or "")
    if driver is None:
        raise OneShotError(f"tool harness {name!r} is not available")
    parts: list[str] = []
    with tempfile.TemporaryDirectory(prefix="team-bot-oneshot-") as cwd:
        req = TurnRequest(prompt=prompt, cwd=cwd, system_prompt=system_prompt, model=model, env=env)
        async for event in driver.run(req, _deny, TurnControl()):
            if isinstance(event, TextDelta):
                parts.append(event.text)
            elif isinstance(event, TurnDone):
                return event.text or "".join(parts)
            elif isinstance(event, TurnError):
                raise OneShotError(event.message)
    return "".join(parts)
