"""A scripted in-process driver for tests and UI development.

Enabled with ``TEAM_BOT_FAKE_HARNESS=true``. It echoes the prompt, and these
directives in the prompt exercise the rest of the system:

* ``!sh <command>`` asks for permission to run a shell command.
* ``!write <path>`` asks for permission to write a file.
* ``!file <relpath> <text>`` asks to write ``text`` (a literal backslash-n for newlines)
  under ``cwd`` and writes it when approved.
* ``!mcp <tool> <json>`` calls a team-bot MCP tool via the proxy command.
* ``!sleep <seconds>`` waits (interruptible).
* ``!think <text>`` reports reasoning.
* ``!usage <used> <window>`` reports context usage.
* ``!fail`` ends the turn with an error.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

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
    ToolRequest,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
)


class FakeDriver:
    """Deterministic driver; see the module docstring for directives."""

    name = "fake"
    label = "Fake (测试)"

    def __init__(self) -> None:
        """Creates the driver with an empty call log."""
        self.calls: list[TurnRequest] = []

    async def detect(self) -> DriverStatus:
        """Always available."""
        return DriverStatus(True, version="fake 1.0")

    async def catalog(self) -> Catalog:
        """Returns two dummy models and efforts."""
        return Catalog(
            [Option("fake-small", "Fake Small"), Option("fake-large", "Fake Large")],
            [Option("low", "low"), Option("high", "high")],
            default_model="fake-small",
            default_effort="low",
        )

    async def run(
        self, req: TurnRequest, approver: Approver, control: TurnControl
    ) -> AsyncIterator[Event]:
        """Runs the scripted turn."""
        self.calls.append(req)
        yield SessionId(req.resume or f"fake-{uuid.uuid4().hex[:8]}")
        out: list[str] = []
        for line in req.prompt.splitlines():
            word, _, arg = line.strip().partition(" ")
            if control.interrupted.is_set():
                yield TurnError("interrupted", interrupted=True)
                return
            if word == "!sh":
                tid = uuid.uuid4().hex[:8]
                yield ToolStarted(tid, "Bash", arg)
                ok = await approver(
                    ToolRequest("Bash", "shell", {"command": arg}, arg, summary=arg)
                )
                yield ToolFinished(tid, ok, "ran" if ok else "denied")
                out.append(f"[sh {'ok' if ok else 'denied'}]")
            elif word == "!task":
                tid, child = uuid.uuid4().hex[:8], uuid.uuid4().hex[:8]
                yield ToolStarted(tid, "Task", arg)
                yield ToolStarted(child, "Bash", "ls", parent=tid)
                yield ToolFinished(child, True, "ran")
                yield ToolFinished(tid, True, "done")
                out.append("[task ok]")
            elif word == "!write":
                tid = uuid.uuid4().hex[:8]
                yield ToolStarted(tid, "Write", arg)
                ok = await approver(ToolRequest("Write", "write", {"file_path": arg}, paths=[arg]))
                yield ToolFinished(tid, ok)
                out.append(f"[write {'ok' if ok else 'denied'}]")
            elif word == "!file":
                rel, _, body = arg.partition(" ")
                path = Path(req.cwd) / rel
                ok = await approver(
                    ToolRequest("Write", "write", {"file_path": str(path)}, paths=[str(path)])
                )
                if ok:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(body.replace("\\n", "\n"), encoding="utf-8")
                out.append(f"[file {'ok' if ok else 'denied'}]")
            elif word == "!mcp":
                out.append(await _call_mcp(req, arg))
            elif word == "!sleep":
                try:
                    await asyncio.wait_for(control.interrupted.wait(), float(arg or 1))
                    yield TurnError("interrupted", interrupted=True)
                    return
                except TimeoutError:
                    pass
            elif word == "!think":
                yield Thinking(arg)
            elif word == "!usage":
                parts = arg.split()
                used = int(parts[0])
                window = int(parts[1]) if len(parts) > 1 and int(parts[1]) else None
                inp = int(parts[2]) if len(parts) > 2 else None
                out_tokens = int(parts[3]) if len(parts) > 3 else None
                cost = float(parts[4]) if len(parts) > 4 else None
                yield Usage(
                    context_tokens=used,
                    context_window=window,
                    input_tokens=inp,
                    output_tokens=out_tokens,
                    cost_usd=cost,
                )
            elif word == "!fail":
                yield TurnError("fake failure")
                return
            else:
                chunk = f"echo: {line}\n"
                out.append(chunk.rstrip())
                yield TextDelta(chunk)
        yield TurnDone("\n".join(out))


async def _call_mcp(req: TurnRequest, arg: str) -> str:
    """Invokes a tool on the first MCP server through a one-shot stdio session."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    tool, _, raw = arg.partition(" ")
    if not req.mcp:
        return "[mcp unavailable]"
    spec = req.mcp[0]
    params = StdioServerParameters(command=spec.command, args=spec.args, env=spec.env or None)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool(tool, json.loads(raw or "{}"))
    texts = [getattr(c, "text", "") for c in result.content]
    return f"[mcp {tool}: {' '.join(texts)}]"
