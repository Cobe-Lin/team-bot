"""Driver for Claude Code via the Claude Agent SDK."""

import asyncio
import contextlib
from collections.abc import AsyncIterator

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    ThinkingBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from team_bot.harness.base import (
    Approver,
    Catalog,
    DriverStatus,
    Event,
    Option,
    SessionId,
    TextDelta,
    Thinking,
    ToolFinished,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
    classify_tool,
)
from team_bot.harness.probe import probe_cli

# Full model ids, so bots pin an exact model instead of a moving alias.
_MODELS = [
    Option("claude-opus-5-5", "Claude Opus 5.5"),
    Option("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    Option("claude-haiku-5-5", "Claude Haiku 5.5"),
    Option("claude-fable-5-1", "Claude Fable 5.1"),
]
_EFFORTS = [Option(e, e) for e in ("low", "medium", "high", "xhigh", "max")]


def context_tokens(usage: dict | None) -> int | None:
    """Tokens a model call had in context: fresh, cached and generated."""
    if not usage:
        return None
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    total = sum(int(usage.get(k) or 0) for k in keys) + int(usage.get("output_tokens") or 0)
    return total or None


def result_usage(msg: ResultMessage) -> Usage:
    """Turn totals from the final message, with the main model's window."""
    window = None
    models = list((msg.model_usage or {}).values())
    if models:
        main = max(
            models,
            key=lambda m: (m.get("inputTokens") or 0) + (m.get("cacheReadInputTokens") or 0),
        )
        window = main.get("contextWindow") or None
    usage = msg.usage or {}
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    cache_create = int(usage.get("cache_creation_input_tokens") or 0)
    billed = int(usage.get("input_tokens") or 0) + cache_read + cache_create
    return Usage(
        context_window=window,
        input_tokens=billed or None,
        output_tokens=usage.get("output_tokens"),
        cache_read_tokens=cache_read or None,
        cache_creation_tokens=cache_create or None,
        cost_usd=msg.total_cost_usd,
    )


def _result_text(content: object) -> str:
    """Flattens a tool result's content into text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return ""


class ClaudeDriver:
    """Runs turns through the ``claude`` CLI.

    The user's own Claude settings files are not loaded (``setting_sources`` is
    left empty), so their allow-rules cannot bypass team-bot's approval gate.
    """

    name = "claude"
    label = "Claude Code"

    async def detect(self) -> DriverStatus:
        """Reports whether ``claude`` is installed."""
        return await probe_cli("claude", "--version")

    async def catalog(self) -> Catalog:
        """Returns the models and efforts Claude Code accepts."""
        return Catalog(_MODELS, _EFFORTS, default_model=None, default_effort="high")

    def _options(self, req: TurnRequest, approver: Approver) -> ClaudeAgentOptions:
        async def can_use_tool(
            tool: str, tool_input: dict, _ctx: ToolPermissionContext
        ) -> PermissionResultAllow | PermissionResultDeny:
            if tool.startswith("mcp__team-bot__"):
                return PermissionResultAllow()
            if await approver(classify_tool(tool, tool_input)):
                return PermissionResultAllow()
            return PermissionResultDeny(message="Denied by team-bot approval policy.")

        return ClaudeAgentOptions(
            cwd=req.cwd,
            system_prompt={"type": "preset", "preset": "claude_code", "append": req.system_prompt},
            model=None if req.model in (None, "default") else req.model,
            effort=req.effort,
            resume=req.resume,
            env=req.env,
            mcp_servers={
                s.name: {"type": "stdio", "command": s.command, "args": s.args, "env": s.env}
                for s in req.mcp
            },
            can_use_tool=can_use_tool,
            include_partial_messages=True,
            permission_mode="default",
            add_dirs=req.writable_roots,
            # Without this the CLI loads ~/.claude/settings.json, whose env
            # (e.g. a relay) overrides the account in ``env`` and whose
            # allow-rules would skip the approval gate.
            setting_sources=[],
            # Skills inside these are discovered by the CLI; the Skill tool
            # itself still goes through ``can_use_tool``.
            plugins=[{"type": "local", "path": p} for p in req.plugins],
        )

    async def run(
        self, req: TurnRequest, approver: Approver, control: TurnControl
    ) -> AsyncIterator[Event]:
        """Runs one turn, streaming events."""
        text: list[str] = []
        streamed = thought = False
        try:
            async with ClaudeSDKClient(self._options(req, approver)) as client:
                watcher = asyncio.create_task(_interrupt_on(control, client))
                try:
                    await client.query(req.prompt if req.resume else req.fresh_prompt())
                    async for msg in client.receive_response():
                        if isinstance(msg, SystemMessage) and msg.subtype == "init":
                            if sid := msg.data.get("session_id"):
                                yield SessionId(sid)
                        elif isinstance(msg, StreamEvent):
                            ev = msg.event
                            delta = ev.get("delta") or {}
                            if (
                                ev.get("type") == "content_block_delta"
                                and delta.get("type") == "text_delta"
                                and msg.parent_tool_use_id is None
                            ):
                                streamed = True
                                text.append(delta["text"])
                                yield TextDelta(delta["text"])
                            elif (
                                ev.get("type") == "content_block_delta"
                                and delta.get("type") == "thinking_delta"
                                and msg.parent_tool_use_id is None
                            ):
                                thought = True
                                yield Thinking(delta.get("thinking", ""))
                        elif isinstance(msg, AssistantMessage):
                            if msg.parent_tool_use_id is None and (
                                used := context_tokens(msg.usage)
                            ):
                                yield Usage(context_tokens=used)
                            for block in msg.content:
                                if isinstance(block, ToolUseBlock):
                                    req_ = classify_tool(block.name, block.input)
                                    yield ToolStarted(
                                        block.id,
                                        block.name,
                                        req_.summary,
                                        block.input,
                                        parent=msg.parent_tool_use_id,
                                    )
                                elif isinstance(block, ThinkingBlock):
                                    if not thought and msg.parent_tool_use_id is None:
                                        yield Thinking(block.thinking)
                                elif (
                                    not streamed
                                    and msg.parent_tool_use_id is None
                                    and hasattr(block, "text")
                                ):
                                    text.append(block.text)
                                    yield TextDelta(block.text)
                        elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                            for block in msg.content:
                                if isinstance(block, ToolResultBlock):
                                    yield ToolFinished(
                                        block.tool_use_id,
                                        not block.is_error,
                                        _result_text(block.content)[:4000],
                                    )
                        elif isinstance(msg, ResultMessage):
                            yield SessionId(msg.session_id)
                            yield result_usage(msg)
                            if control.interrupted.is_set():
                                yield TurnError("interrupted", interrupted=True)
                            elif msg.is_error:
                                yield TurnError(msg.result or msg.subtype or "claude error")
                            else:
                                yield TurnDone(msg.result or "".join(text))
                            return
                finally:
                    watcher.cancel()
        except Exception as exc:  # noqa: BLE001 - surfaced to the chat as an error
            yield TurnError(f"claude: {exc}", interrupted=control.interrupted.is_set())
            return
        yield TurnError("claude exited without a result", interrupted=control.interrupted.is_set())


async def _interrupt_on(control: TurnControl, client: ClaudeSDKClient) -> None:
    await control.interrupted.wait()
    with contextlib.suppress(Exception):
        await client.interrupt()
