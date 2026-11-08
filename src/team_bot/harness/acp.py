"""Driver for agents speaking the Agent Client Protocol (ACP) over stdio.

ACP agents include ``gemini --experimental-acp``, ``qwen --acp``,
``opencode acp``, ``kimi acp`` (Kimi Code), ``deepseek serve --acp``
(DeepSeek-TUI), ``codebuddy --acp`` (Tencent CodeBuddy Code, the agent inside
WorkBuddy) and ``zcode-acp-server`` (community bridge for Zhipu ZCode).
The bot's system prompt is prepended to the first prompt of a session, since
ACP has no system-prompt field.
"""

import asyncio
import contextlib
import logging
import re
import shlex
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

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

ZCODE_BUNDLED = Path("/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs")
"""The ZCode CLI shipped inside the macOS desktop app (not on PATH)."""

CODEBUDDY_HINT = (
    "安装 CodeBuddy Code：npm i -g @tencent-ai/codebuddy-code，"
    "再运行一次 codebuddy 用 WorkBuddy 同一账号登录"
)
ZCODE_HINT = "安装 ZCode ACP 桥：npm i -g zcode-acp-server（会复用 ZCode 桌面端的登录）"


def _zcode_version_cmd() -> str:
    """Prefers ``zcode`` on PATH, else the CLI bundled with ZCode.app."""
    if shutil.which("zcode") is None and ZCODE_BUNDLED.is_file() and shutil.which("node"):
        return f"node {shlex.quote(str(ZCODE_BUNDLED))} --version"
    return "zcode --version"


def _known_agents() -> list[dict]:
    """Constructor arguments for every ACP agent team-bot can launch."""
    return [
        {"name": "gemini", "label": "Gemini CLI", "command": "gemini --experimental-acp"},
        {"name": "qwen", "label": "Qwen Code", "command": "qwen --acp"},
        {"name": "opencode", "label": "OpenCode", "command": "opencode acp"},
        {"name": "kimi", "label": "Kimi Code", "command": "kimi acp"},
        {"name": "deepseek", "label": "DeepSeek TUI", "command": "deepseek serve --acp"},
        {
            "name": "codebuddy",
            "label": "CodeBuddy Code（WorkBuddy）",
            "command": "codebuddy --acp",
            "install_hint": CODEBUDDY_HINT,
            "model_flag": "--model",
            "effort_flag": "--effort",
        },
        {
            "name": "zcode",
            "label": "ZCode",
            "command": "zcode-acp-server",
            "version_cmd": _zcode_version_cmd(),
            "install_hint": ZCODE_HINT,
        },
    ]


def parse_help_catalog(text: str) -> Catalog:
    """Reads models and efforts from a CLI's ``--help`` text.

    Matches CodeBuddy-style lines such as ``--model <model> ... Currently
    supported: (auto, glm-5.1, ...)`` and ``--effort <level> Reasoning effort
    level (low, medium, high)``.

    Args:
        text: Output of ``<cli> --help``.

    Returns:
        The catalog; just the agent default when nothing is listed.
    """

    def listed(pattern: str) -> list[str]:
        m = re.search(pattern, text, re.S)
        return [x.strip() for x in m.group(1).split(",") if x.strip()] if m else []

    models = listed(r"--model\b.*?[Cc]urrently supported:\s*\(([^)]*)\)")
    efforts = listed(r"--effort\b[^\n(]*\(([^)]*)\)")
    if not models:
        return Catalog([Option("default", "默认")], [], default_model="default")
    return Catalog(
        [Option(m, "自动" if m == "auto" else m) for m in models],
        [Option(e, e) for e in efforts],
        default_model=models[0],
    )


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
        install_hint: Shown when the agent is missing.
        model_flag: CLI flag selecting a model; enables reading the model
            list from ``--help``.
        effort_flag: CLI flag selecting a reasoning effort.
    """

    def __init__(
        self,
        name: str,
        label: str,
        command: str,
        version_cmd: str | None = None,
        *,
        install_hint: str | None = None,
        model_flag: str | None = None,
        effort_flag: str | None = None,
    ) -> None:
        """Creates a driver for ``command``."""
        self.name = name
        self.label = label
        self.argv = shlex.split(command)
        self.version_argv = shlex.split(version_cmd) if version_cmd else [self.argv[0], "--version"]
        self.install_hint = install_hint
        self.model_flag = model_flag
        self.effort_flag = effort_flag

    async def detect(self) -> DriverStatus:
        """Reports whether the agent (and the CLI it wraps) is installed."""
        if self.version_argv[0] != self.argv[0] and shutil.which(self.argv[0]) is None:
            status = DriverStatus(False, detail=f"`{self.argv[0]}` not found on PATH")
        else:
            status = await probe_cli(*self.version_argv)
        if not status.available and self.install_hint:
            return DriverStatus(False, status.version, f"{status.detail}。{self.install_hint}")
        return status

    async def catalog(self) -> Catalog:
        """Reads models from ``--help`` when the CLI takes a model flag.

        ACP itself has no portable model list, so other agents just use
        their own default.
        """
        if self.model_flag and shutil.which(self.argv[0]):
            proc = await asyncio.create_subprocess_exec(
                self.argv[0],
                "--help",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), 30)
            return parse_help_catalog(out.decode(errors="replace"))
        return Catalog([Option("default", "默认")], [], default_model="default")

    def command_for(self, req: TurnRequest) -> list[str]:
        """The agent command line, with model and effort flags when supported."""
        argv = list(self.argv)
        if self.model_flag and req.model and req.model != "default":
            argv += [self.model_flag, req.model]
        if self.effort_flag and req.effort:
            argv += [self.effort_flag, req.effort]
        return argv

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
            self.command_for(req),
            cwd=req.cwd,
            env=req.env,
            on_stderr=lambda s: log.debug("acp: %s", s),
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
    return [AcpDriver(**a) for a in _known_agents()]
