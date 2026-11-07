"""Driver for agents speaking the Agent Client Protocol (ACP) over stdio.

ACP agents include ``gemini --experimental-acp``, ``qwen --acp``,
``opencode acp``, ``kimi acp`` (Kimi Code), ``deepseek serve --acp``
(DeepSeek-TUI) and ``zcode-acp-server`` (community bridge for Zhipu ZCode).
The bot's system prompt is prepended to the first prompt of a session, since
ACP has no system-prompt field.
"""

import asyncio
import contextlib
import logging
import shlex
import shutil
from collections.abc import AsyncIterator

from team_bot import __version__
from team_bot.harness.base import (
    Approver,
    Catalog,
    DriverStatus,
    Event,
    Option,
    SessionId,
    TextDelta,
    ToolFinished,
    ToolKind,
    ToolRequest,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
)
from team_bot.harness.jsonrpc import JsonRpcProcess
from team_bot.harness.probe import probe_cli

log = logging.getLogger(__name__)

_KIND_MAP: dict[str, ToolKind] = {
    "execute": "shell",
    "edit": "write",
    "delete": "write",
    "move": "write",
    "read": "read",
    "search": "read",
    "fetch": "read",
}

KNOWN_AGENTS = [
    ("gemini", "Gemini CLI", "gemini --experimental-acp"),
    ("qwen", "Qwen Code", "qwen --acp"),
    ("opencode", "OpenCode", "opencode acp"),
    ("kimi", "Kimi Code", "kimi acp"),
    ("deepseek", "DeepSeek TUI", "deepseek serve --acp"),
    ("zcode", "ZCode", "zcode-acp-server", "zcode --version"),
]


def _tool_request(tool_call: dict) -> ToolRequest:
    """Normalizes an ACP ``toolCall`` into a :class:`ToolRequest`."""
    kind = _KIND_MAP.get(str(tool_call.get("kind")), "other")
    raw = tool_call.get("rawInput") or {}
    paths = [loc["path"] for loc in tool_call.get("locations") or [] if loc.get("path")]
    command = None
    if kind == "shell":
        command = str(raw.get("command") or tool_call.get("title") or "")
    title = str(tool_call.get("title") or "")
    if title.startswith("mcp__team-bot__") or str(raw.get("server", "")) == "team-bot":
        kind = "mcp"
    return ToolRequest(title or "tool", kind, raw, command=command, paths=paths, summary=title)


def _content_text(content: object) -> str:
    """Extracts text from ACP tool-call content blocks."""
    out = []
    for c in content if isinstance(content, list) else []:
        inner = c.get("content") if isinstance(c, dict) else None
        if isinstance(inner, dict) and inner.get("type") == "text":
            out.append(inner.get("text", ""))
    return "\n".join(out)


class AcpDriver:
    """Runs turns through an ACP agent command.

    Args:
        name: Registry name.
        label: Display name.
        command: Command line launching the agent in ACP mode.
        version_cmd: Command printing the agent version; defaults to
            ``<executable> --version``. Bridges use the wrapped CLI's.
    """

    def __init__(self, name: str, label: str, command: str, version_cmd: str | None = None) -> None:
        """Creates a driver for ``command``."""
        self.name = name
        self.label = label
        self.argv = shlex.split(command)
        self.version_argv = shlex.split(version_cmd) if version_cmd else [self.argv[0], "--version"]

    async def detect(self) -> DriverStatus:
        """Reports whether the agent (and the CLI it wraps) is installed."""
        if self.version_argv[0] != self.argv[0] and shutil.which(self.argv[0]) is None:
            return DriverStatus(False, detail=f"`{self.argv[0]}` not found on PATH")
        return await probe_cli(*self.version_argv)

    async def catalog(self) -> Catalog:
        """ACP has no portable model list; the agent's own default is used."""
        return Catalog([Option("default", "默认")], [], default_model="default")

    async def run(
        self, req: TurnRequest, approver: Approver, control: TurnControl
    ) -> AsyncIterator[Event]:
        """Runs one turn, streaming events."""
        queue: asyncio.Queue[Event] = asyncio.Queue()
        text: list[str] = []
        open_tools: set[str] = set()

        async def on_permission(params: dict) -> dict:
            options = params.get("options") or []
            ok = await approver(_tool_request(params.get("toolCall") or {}))
            wanted = ("allow_once", "allow_always") if ok else ("reject_once", "reject_always")
            for kind in wanted:
                for opt in options:
                    if opt.get("kind") == kind:
                        return {"outcome": {"outcome": "selected", "optionId": opt["optionId"]}}
            return {"outcome": {"outcome": "cancelled"}}

        def on_notification(method: str, params: dict) -> None:
            if method != "session/update":
                return
            upd = params.get("update") or {}
            kind = upd.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = upd.get("content") or {}
                if content.get("type") == "text":
                    text.append(content.get("text", ""))
                    queue.put_nowait(TextDelta(content.get("text", "")))
            elif kind == "tool_call":
                tid = upd.get("toolCallId", "")
                open_tools.add(tid)
                tr = _tool_request(upd)
                queue.put_nowait(ToolStarted(tid, tr.tool, tr.summary, tr.input))
            elif kind == "tool_call_update" and upd.get("status") in ("completed", "failed"):
                tid = upd.get("toolCallId", "")
                if tid in open_tools:
                    open_tools.discard(tid)
                    queue.put_nowait(
                        ToolFinished(
                            tid,
                            upd["status"] == "completed",
                            _content_text(upd.get("content"))[:4000],
                        )
                    )

        rpc = JsonRpcProcess(
            self.argv, cwd=req.cwd, env=req.env, on_stderr=lambda s: log.debug("acp: %s", s)
        )
        rpc.on_request("session/request_permission", on_permission)
        rpc.on_notification(on_notification)
        mcp = [
            {
                "name": s.name,
                "command": s.command,
                "args": s.args,
                "env": [{"name": k, "value": v} for k, v in s.env.items()],
            }
            for s in req.mcp
        ]
        prompt_task: asyncio.Task | None = None
        try:
            await rpc.start()
            init = await rpc.request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "team-bot", "version": __version__},
                },
            )
            can_load = bool((init or {}).get("agentCapabilities", {}).get("loadSession"))
            session_id = None
            if req.resume and can_load:
                with contextlib.suppress(Exception):
                    await rpc.request(
                        "session/load", {"sessionId": req.resume, "cwd": req.cwd, "mcpServers": mcp}
                    )
                    session_id = req.resume
                text.clear()
                while not queue.empty():  # drop replayed history
                    queue.get_nowait()
            prompt = req.prompt
            if session_id is None:
                res = await rpc.request("session/new", {"cwd": req.cwd, "mcpServers": mcp})
                session_id = res["sessionId"]
                if req.system_prompt:
                    prompt = f"<instructions>\n{req.system_prompt}\n</instructions>\n\n{prompt}"
            yield SessionId(session_id)
            prompt_task = asyncio.create_task(
                rpc.request(
                    "session/prompt",
                    {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
                )
            )
            cancel_task = asyncio.create_task(control.interrupted.wait())
            cancelled = False
            while True:
                get = asyncio.create_task(queue.get())
                waits = {get, prompt_task} | ({cancel_task} if not cancelled else set())
                done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                if get in done:
                    yield get.result()
                    continue
                get.cancel()
                if cancel_task in done and not cancelled:
                    cancelled = True
                    await rpc.notify("session/cancel", {"sessionId": session_id})
                    continue
                while not queue.empty():
                    yield queue.get_nowait()
                result = prompt_task.result() or {}
                stop = result.get("stopReason")
                if stop == "cancelled" or cancelled:
                    yield TurnError("interrupted", interrupted=True)
                elif stop in ("refusal",):
                    yield TurnError(f"agent stopped: {stop}")
                else:
                    yield TurnDone("".join(text))
                return
        except Exception as exc:  # noqa: BLE001 - surfaced to the chat as an error
            yield TurnError(f"{self.name}: {exc}", interrupted=control.interrupted.is_set())
        finally:
            if prompt_task and not prompt_task.done():
                prompt_task.cancel()
            await rpc.close()


def known_acp_drivers() -> list[AcpDriver]:
    """Returns drivers for the ACP agents team-bot knows how to launch."""
    return [AcpDriver(*a) for a in KNOWN_AGENTS]
