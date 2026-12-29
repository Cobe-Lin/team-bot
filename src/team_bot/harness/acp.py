"""Driver for agents speaking the Agent Client Protocol (ACP) over stdio.

ACP agents include ``gemini --experimental-acp``, ``agy acp`` (Antigravity),
``qwen --acp``, ``opencode acp``, ``kimi acp`` (Kimi Code), ``dsh acp``
(DeepSeek Harness), ``codebuddy --acp`` (Tencent CodeBuddy Code, the agent inside
WorkBuddy) and ``zcode-acp-server`` (community bridge for Zhipu ZCode).
The bot's system prompt is prepended to the first prompt of a session, since
ACP has no system-prompt field.
"""

import asyncio
import contextlib
import logging
import os
import re
import shlex
import shutil
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from team_bot import __version__
from team_bot.harness import zcode_cli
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
    ToolKind,
    ToolRequest,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
    classify_tool,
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

ANTIGRAVITY_HINT = (
    "安装 Antigravity CLI：curl -fsSL https://antigravity.google/cli/install.sh | bash，"
    "再运行一次 agy 登录"
)
CODEBUDDY_HINT = (
    "安装 CodeBuddy Code：npm i -g @tencent-ai/codebuddy-code，"
    "再运行一次 codebuddy 用 WorkBuddy 同一账号登录"
)
ZCODE_HINT = (
    "在系统设置里一键安装 ZCode（或 npm i -g zcode-acp-server；Linux 服务器会自动下载官方 CLI），"
    "再在服务器终端运行 zcode login 登录；macOS 上先安装并登录 ZCode 桌面端"
)


_INIT_PARAMS = {
    "protocolVersion": 1,
    "clientCapabilities": {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    },
    "clientInfo": {"name": "team-bot", "version": __version__},
}


def find_zcode_cli() -> str | None:
    """The ZCode CLI the bridge should use, found the way the bridge does.

    Order: ``ZCODE_BIN``, the CLI inside ZCode.app, the one team-bot unpacks
    on Linux servers (see :mod:`zcode_cli`), then ``zcode`` on PATH. A known
    ``zcode.cjs`` wins over PATH because a ``zcode`` launcher script hides
    where the CLI lives, and the bridge needs the ``provider`` table next to
    it to use Coding Plan API keys ("provider table has no bigmodel Coding
    Plan" otherwise).
    """
    custom = os.environ.get("ZCODE_BIN", "").strip()
    if custom:
        return custom
    if ZCODE_BUNDLED.is_file():
        return str(zcode_cli.app_cli(ZCODE_BUNDLED))
    if zcode_cli.cli_path().is_file():
        return str(zcode_cli.cli_path())
    return "zcode" if shutil.which("zcode") else None


def _zcode_version_cmd(cli: str | None) -> str:
    """Prints the CLI version; a ``.cjs``/``.js`` file runs through ``node``."""
    if cli is None:
        return "zcode --version"
    run = "node " if cli.endswith((".cjs", ".js")) else ""
    return f"{run}{shlex.quote(cli)} --version"


def _known_agents() -> list[dict]:
    """Constructor arguments for every ACP agent team-bot can launch."""
    zcode = find_zcode_cli()
    zcode_env = {"ZCODE_ACP_MODE": "build"}
    if zcode and zcode != "zcode":
        # The bridge finds ZCode.app by itself but not team-bot's Linux install.
        zcode_env["ZCODE_BIN"] = zcode
    return [
        {"name": "gemini", "label": "Gemini CLI", "command": "gemini --experimental-acp"},
        {
            "name": "antigravity",
            "label": "Antigravity",
            "command": "agy acp",
            "install_hint": ANTIGRAVITY_HINT,
            "add_dir_flag": "--add-dir",
            "gemini_dir_env": "TEAM_BOT_ANTIGRAVITY_DIR",
            "session_catalog": True,
            # Force "default" so a user's auto/accept-edits setting cannot skip
            # session/request_permission and bypass team-bot's danger rules.
            "mode": "default",
        },
        {"name": "qwen", "label": "Qwen Code", "command": "qwen --acp"},
        {"name": "opencode", "label": "OpenCode", "command": "opencode acp"},
        {"name": "kimi", "label": "Kimi Code", "command": "kimi acp"},
        {
            "name": "deepseek",
            "label": "DeepSeek Harness",
            # The automation-only ACP server; it offers model and reasoning
            # effort as session config options.
            "command": "dsh acp",
            "session_catalog": True,
        },
        {
            "name": "codebuddy",
            "label": "CodeBuddy Code（WorkBuddy）",
            "command": "codebuddy --acp",
            "install_hint": CODEBUDDY_HINT,
            "model_flag": "--model",
            "effort_flag": "--effort",
            "plugin_flag": "--plugin-dir",
        },
        {
            "name": "zcode",
            "label": "ZCode",
            "command": "zcode-acp-server",
            "version_cmd": _zcode_version_cmd(zcode),
            "install_hint": ZCODE_HINT,
            "session_catalog": True,
            # The bridge defaults to "yolo", which never asks permission and so
            # bypasses team-bot's danger approvals. "build" asks before tools.
            "env": zcode_env,
        },
    ]


def _flatten(options: list) -> list[dict]:
    """Select options with ACP option groups (``{group, options}``) expanded."""
    out: list[dict] = []
    for o in options:
        if isinstance(o, dict) and isinstance(o.get("options"), list):
            out.extend(x for x in o["options"] if isinstance(x, dict))
        elif isinstance(o, dict):
            out.append(o)
    return out


def _config_options(session: dict) -> dict[str, dict]:
    """Model, effort and mode selectors from a ``session/new`` result.

    Reads ACP ``configOptions`` (category ``model`` / ``thought_level`` /
    ``mode``) and falls back to the older ``models.availableModels`` field.

    Args:
        session: Result of ``session/new`` or ``session/load``.

    Returns:
        ``{"model": opt, "effort": opt, "mode": opt}`` with whichever were
        found, where ``opt`` has ``id``, ``current`` and ``options`` as
        ``(value, label)``. A legacy model list has ``id`` ``None``.
    """
    found: dict[str, dict] = {}
    for opt in session.get("configOptions") or []:
        role = {"model": "model", "thought_level": "effort", "mode": "mode"}.get(
            opt.get("category")
        )
        if role and role not in found and opt.get("type") == "select":
            choices = [
                (str(o["value"]), str(o.get("name") or o["value"]))
                for o in _flatten(opt.get("options") or [])
                if "value" in o
            ]
            if choices:
                found[role] = {
                    "id": opt.get("id"),
                    "current": opt.get("currentValue"),
                    "options": choices,
                }
    legacy = session.get("models") or {}
    if "model" not in found and legacy.get("availableModels"):
        found["model"] = {
            "id": None,
            "current": legacy.get("currentModelId"),
            "options": [
                (str(m["modelId"]), str(m.get("name") or m["modelId"]))
                for m in legacy["availableModels"]
                if isinstance(m, dict) and "modelId" in m
            ],
        }
    return found


def parse_session_catalog(session: dict) -> Catalog:
    """Builds a catalog from the selectors a ``session/new`` result offers.

    Args:
        session: Result of ``session/new``.

    Returns:
        The catalog; just the agent default when nothing is offered.
    """
    found = _config_options(session)
    model, effort = found.get("model"), found.get("effort")
    if not model:
        return Catalog([Option("default", "默认")], [], default_model="default")
    return Catalog(
        [Option(v, label) for v, label in model["options"]],
        [Option(v, label) for v, label in effort["options"]] if effort else [],
        default_model=model["current"],
        default_effort=effort["current"] if effort else None,
    )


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
    raw = tool_call.get("rawInput") or {}
    kind = _KIND_MAP.get(str(tool_call.get("kind")), "other")
    if kind == "other":
        # ZCode labels tool calls "other" (or omits kind) but names the
        # native tool in _meta; classify by that so danger rules still apply.
        native = ((tool_call.get("_meta") or {}).get("claudeCode") or {}).get("toolName")
        if native:
            kind = classify_tool(str(native), raw).kind
        if kind == "other" and isinstance(raw.get("command") or raw.get("CommandLine"), str):
            kind = "shell"
    paths = [loc["path"] for loc in tool_call.get("locations") or [] if loc.get("path")]
    if not paths:
        paths = [
            str(raw[k])
            for k in ("file_path", "path", "Path", "TargetFile", "notebook_path")
            if isinstance(raw.get(k), str) and raw[k]
        ]
    command = None
    if kind == "shell":
        command = str(raw.get("command") or raw.get("CommandLine") or tool_call.get("title") or "")
    title = str(tool_call.get("title") or "")
    name = str(tool_call.get("name") or "")
    tool = title or name or "tool"
    if title.startswith("mcp__team-bot__") or str(raw.get("server", "")) == "team-bot":
        kind = "mcp"
    elif name.startswith("mcp__team-bot__"):
        kind = "mcp"
        tool = name
    elif name.startswith("mcp_team-bot_"):
        # Antigravity names MCP tools ``mcp_<server>_<tool>`` with single
        # underscores; normalize so danger rules (``rsplit("__", 1)``) match.
        kind = "mcp"
        tool = f"mcp__team-bot__{name.removeprefix('mcp_team-bot_')}"
    return ToolRequest(tool, kind, raw, command=command, paths=paths, summary=title)


def _content_text(content: object) -> str:
    """Extracts text from ACP tool-call content blocks."""
    out = []
    for c in content if isinstance(content, list) else []:
        inner = c.get("content") if isinstance(c, dict) else None
        if isinstance(inner, dict) and inner.get("type") == "text":
            out.append(inner.get("text", ""))
    return "\n".join(out)


def _tool_output(upd: dict) -> str:
    """Extracts display text from an ACP ``tool_call_update``."""
    text = _content_text(upd.get("content"))
    if text:
        return text
    raw = upd.get("rawOutput")
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        for key in ("output", "text", "content", "result", "error", "message"):
            val = raw.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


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
        plugin_flag: CLI flag loading a Claude Code plugin directory; given
            once per mounted plugin (and the bundle of mounted skills).
        add_dir_flag: CLI flag granting access to an extra workspace directory;
            given once per entry in ``req.writable_roots``.
        session_catalog: Read models and efforts from the selectors a new
            ACP session offers, and pick them through
            ``session/set_config_option`` (or ``session/set_model``).
        mode: ACP ``mode`` config option value to enforce on every session
            (e.g. ``default`` so tool calls still ask for permission).
        env: Environment the agent always gets; wins over the bot's.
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
        plugin_flag: str | None = None,
        add_dir_flag: str | None = None,
        gemini_dir_env: str | None = None,
        session_catalog: bool = False,
        mode: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        """Creates a driver for ``command``."""
        self.name = name
        self.label = label
        self.argv = shlex.split(command)
        self.version_argv = shlex.split(version_cmd) if version_cmd else [self.argv[0], "--version"]
        self.install_hint = install_hint
        self.model_flag = model_flag
        self.effort_flag = effort_flag
        self.plugin_flag = plugin_flag
        self.add_dir_flag = add_dir_flag
        self.gemini_dir_env = gemini_dir_env
        self.session_catalog = session_catalog
        self.mode = mode
        self.env = env or {}

    def _process_spec(
        self, argv: list[str], env: dict[str, str]
    ) -> tuple[list[str], dict[str, str]]:
        """Translates internal account-isolation env vars into CLI flags."""
        out_argv = list(argv)
        out_env = dict(env)
        if self.gemini_dir_env:
            gemini_dir = out_env.pop(self.gemini_dir_env, "").strip()
            if gemini_dir:
                out_argv += ["--gemini-dir", gemini_dir]
        return out_argv, out_env

    async def detect(self) -> DriverStatus:
        """Reports whether the agent (and the CLI it wraps) is installed."""
        if self.version_argv[0] != self.argv[0] and shutil.which(self.argv[0]) is None:
            status = DriverStatus(False, detail=f"`{self.argv[0]}` not found on PATH")
        else:
            status = await probe_cli(*self.version_argv)
        if not status.available and self.install_hint:
            return DriverStatus(
                False, status.version, f"{status.detail}。{self.install_hint}", status.found
            )
        return status

    async def catalog(self, env: dict[str, str] | None = None, *, refresh: bool = False) -> Catalog:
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
        if self.session_catalog and shutil.which(self.argv[0]):
            if self.name == "zcode":
                cli = self.env.get("ZCODE_BIN") or find_zcode_cli()
                if cli and cli != "zcode":
                    await zcode_cli.refresh_builtin_config(Path(cli), force=refresh)
            probe_argv, probe_env = self._process_spec(self.argv, {**(env or {}), **self.env})
            with tempfile.TemporaryDirectory() as cwd:
                rpc = JsonRpcProcess(probe_argv, cwd=cwd, env=probe_env)
                try:
                    await rpc.start()
                    await asyncio.wait_for(rpc.request("initialize", _INIT_PARAMS), 30)
                    res = await asyncio.wait_for(
                        rpc.request("session/new", {"cwd": cwd, "mcpServers": []}), 30
                    )
                    return await self._session_catalog(rpc, res or {})
                finally:
                    await rpc.close()
        return Catalog([Option("default", "默认")], [], default_model="default")

    async def _session_catalog(self, rpc: JsonRpcProcess, session: dict) -> Catalog:
        """Builds a catalog from ``session/new``, probing per-model effort options."""
        base = parse_session_catalog(session)
        found = _config_options(session)
        model_opt = found.get("model")
        session_id = session.get("sessionId")
        if (
            not session_id
            or not model_opt
            or model_opt["id"] is None
            or len(model_opt["options"]) <= 1
            or (found.get("effort") is None and self.name != "antigravity")
        ):
            return base
        model_efforts: dict[str, list[Option]] = {}
        all_efforts: dict[str, Option] = {o.id: o for o in base.efforts}
        current = model_opt["current"]
        if current:
            model_efforts[str(current)] = list(base.efforts)
        got_dynamic = False
        for mid, _ in model_opt["options"]:
            if mid == current:
                continue
            with contextlib.suppress(Exception):
                updated = await asyncio.wait_for(
                    rpc.request(
                        "session/set_config_option",
                        {"sessionId": session_id, "configId": model_opt["id"], "value": mid},
                    ),
                    5,
                )
                if isinstance(updated, dict) and updated.get("configOptions") is not None:
                    got_dynamic = True
                    eff = _config_options(updated).get("effort")
                    opts = [Option(v, label) for v, label in eff["options"]] if eff else []
                    model_efforts[mid] = opts
                    for o in opts:
                        all_efforts.setdefault(o.id, o)
        if not got_dynamic:
            return base
        return Catalog(
            base.models,
            list(all_efforts.values()),
            default_model=base.default_model,
            default_effort=base.default_effort,
            model_efforts=model_efforts,
        )

    async def _select(
        self, rpc: JsonRpcProcess, session_id: str, session: dict, req: TurnRequest
    ) -> None:
        """Applies the requested model, effort and mode through session config options."""
        found = _config_options(session)
        steps: list[tuple[str, str | None]] = [("model", req.model), ("effort", req.effort)]
        if self.mode:
            steps.append(("mode", self.mode))
        for role, value in steps:
            opt = found.get(role)
            if not opt:
                continue
            offered = [v for v, _ in opt["options"]]
            if value and value != "default":
                matched = _match_offered(role, value, offered)
                if matched is None:
                    log.warning("%s: %s %r not offered", self.name, role, value)
                value = matched
            if role == "mode":
                if not value or value not in offered or value == opt["current"]:
                    continue
            else:
                if not value or value == "default":
                    # Agents such as ZCode refuse to run without a current model
                    # ("Select a model before continuing"), e.g. right after a bot
                    # switched harness and its model was cleared.
                    if role != "model" or opt["current"] in offered or not offered:
                        continue
                    value = offered[0]
                if value == opt["current"]:
                    continue
            if opt["id"] is None:
                await rpc.request("session/set_model", {"sessionId": session_id, "modelId": value})
            else:
                updated = await rpc.request(
                    "session/set_config_option",
                    {"sessionId": session_id, "configId": opt["id"], "value": value},
                )
                # Switching model can narrow the offered thought levels (e.g.
                # Antigravity drops xhigh on models that do not support it).
                if isinstance(updated, dict) and updated.get("configOptions"):
                    found = _config_options(updated)

    def command_for(self, req: TurnRequest) -> list[str]:
        """The agent command line, with model, effort, plugin and dir flags when supported."""
        argv = list(self.argv)
        if self.model_flag and req.model and req.model != "default":
            argv += [self.model_flag, req.model]
        if self.effort_flag and req.effort:
            argv += [self.effort_flag, req.effort]
        if self.plugin_flag:
            for path in req.plugins:
                argv += [self.plugin_flag, path]
        if self.add_dir_flag:
            for path in req.writable_roots:
                argv += [self.add_dir_flag, path]
        return argv

    async def run(
        self, req: TurnRequest, approver: Approver, control: TurnControl
    ) -> AsyncIterator[Event]:
        """Runs one turn, streaming events.

        If an ACP agent (such as ``agy acp``) fails mid-turn due to an expired
        OAuth token (``UNAUTHENTICATED`` / ``401``), closes the stale process
        and retries once in a fresh process resuming the same session so the
        newly refreshed token is picked up. If recovery still fails or cannot
        safely resume, yields :class:`TurnError` instead of a false
        :class:`TurnDone`.
        """
        mcp = [
            {
                "name": s.name,
                "command": s.command,
                "args": s.args,
                "env": [{"name": k, "value": v} for k, v in s.env.items()],
            }
            for s in req.mcp
        ]
        state = _TurnState()
        cancel_task = asyncio.create_task(control.interrupted.wait())
        try:
            for auth_attempt in range(_MAX_AUTH_RETRIES + 1):
                state.retry_auth = False
                async for event in self._run_attempt(
                    req, mcp, approver, control, cancel_task, state, auth_attempt
                ):
                    yield event
                if not state.retry_auth:
                    return
                log.warning(
                    "%s: auth error on session %s (%s); retrying in a fresh process",
                    self.name,
                    state.last_session_id,
                    state.last_auth_error,
                )
                yield Thinking(
                    "检测到认证令牌过期（401 UNAUTHENTICATED），正在自动重启连接并继续执行…\n"
                )
        except Exception as exc:  # noqa: BLE001 - surfaced to the chat as an error
            yield TurnError(f"{self.name}: {exc}", interrupted=control.interrupted.is_set())
        finally:
            if not cancel_task.done():
                cancel_task.cancel()

    async def _run_attempt(
        self,
        req: TurnRequest,
        mcp: list[dict],
        approver: Approver,
        control: TurnControl,
        cancel_task: asyncio.Task[bool],
        state: "_TurnState",
        auth_attempt: int,
    ) -> AsyncIterator[Event]:
        """Executes a single ACP subprocess attempt, updating ``state`` if a retry is needed."""
        queue: asyncio.Queue[Event] = asyncio.Queue()
        text: list[str] = []
        message_texts: dict[str, str] = {}
        open_tools: set[str] = set()
        calls: dict[str, dict] = {}
        held_auth_chunk: str | None = None
        inline_auth_error: str | None = None
        attempt_progress = False

        def flush_held_auth() -> None:
            nonlocal held_auth_chunk, inline_auth_error, attempt_progress
            if held_auth_chunk is None:
                return
            chunk = held_auth_chunk
            held_auth_chunk = None
            inline_auth_error = None
            text.append(chunk)
            attempt_progress = True
            queue.put_nowait(TextDelta(chunk))

        async def on_permission(params: dict) -> dict:
            options = params.get("options") or []
            asked = params.get("toolCall") or {}
            # Some agents send a bare toolCall here; fill in what tool_call said.
            known = calls.get(str(asked.get("toolCallId", "")), {})
            merged = {**known, **{k: v for k, v in asked.items() if v is not None}}
            ok = await approver(_tool_request(merged))
            wanted = ("allow_once", "allow_always") if ok else ("reject_once", "reject_always")
            for kind in wanted:
                for opt in options:
                    if opt.get("kind") == kind:
                        return {"outcome": {"outcome": "selected", "optionId": opt["optionId"]}}
            return {"outcome": {"outcome": "cancelled"}}

        def on_notification(method: str, params: dict) -> None:
            nonlocal held_auth_chunk, inline_auth_error, attempt_progress
            if method != "session/update":
                return
            upd = params.get("update") or {}
            kind = upd.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = upd.get("content") or {}
                if content.get("type") == "text":
                    chunk = content.get("text", "")
                    if not chunk:
                        return
                    mid = str(upd.get("messageId") or "")
                    if held_auth_chunk is not None:
                        if chunk == held_auth_chunk:
                            return
                        flush_held_auth()
                    if mid and chunk == message_texts.get(mid, ""):
                        # ZCode re-sends each finished message of the turn as
                        # one complete chunk after streaming it; without this
                        # check every reply would appear twice.
                        return
                    if mid:
                        message_texts[mid] = message_texts.get(mid, "") + chunk
                    elif chunk == "".join(text):
                        # The same replay from an agent that sends no ids.
                        return
                    if err := _extract_inline_auth_error(chunk):
                        # Hold the warning chunk until turn end: if the agent
                        # stops right here, treat it as an auth error rather
                        # than a normal reply; if more text follows, flush it.
                        held_auth_chunk = chunk
                        inline_auth_error = err
                        return
                    text.append(chunk)
                    if chunk.strip():
                        attempt_progress = True
                    queue.put_nowait(TextDelta(chunk))
            elif kind == "usage_update":
                cost = upd.get("cost") or {}
                queue.put_nowait(
                    Usage(
                        context_tokens=_int(upd.get("used")),
                        context_window=_int(upd.get("size")),
                        cost_usd=cost.get("amount") if cost.get("currency") == "USD" else None,
                    )
                )
            elif kind == "agent_thought_chunk":
                content = upd.get("content") or {}
                if content.get("type") == "text" and content.get("text"):
                    queue.put_nowait(Thinking(content["text"]))
            elif kind == "tool_call":
                flush_held_auth()
                tid = upd.get("toolCallId", "")
                calls[tid] = {**calls.get(tid, {}), **upd}
                if tid in open_tools:
                    return
                open_tools.add(tid)
                attempt_progress = True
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
                            _tool_output(upd)[:4000],
                        )
                    )

        run_argv, run_env = self._process_spec(self.command_for(req), {**req.env, **self.env})
        rpc = JsonRpcProcess(
            run_argv,
            cwd=req.cwd,
            env=run_env,
            on_stderr=lambda s: log.debug("acp: %s", s),
        )
        rpc.on_request("session/request_permission", on_permission)
        rpc.on_notification(on_notification)
        prompt_task: asyncio.Task | None = None
        session_id: str | None = None
        can_load = False

        try:
            await rpc.start()
            init = await rpc.request("initialize", _INIT_PARAMS)
            can_load = bool((init or {}).get("agentCapabilities", {}).get("loadSession"))
            resume = (state.retry_resume if auth_attempt > 0 else req.resume) if can_load else None
            while True:
                session_id = None
                session: dict = {}
                if resume:
                    with contextlib.suppress(Exception):
                        session = (
                            await rpc.request(
                                "session/load",
                                {"sessionId": resume, "cwd": req.cwd, "mcpServers": mcp},
                            )
                            or {}
                        )
                        session_id = resume
                    text.clear()
                    message_texts.clear()
                    open_tools.clear()
                    calls.clear()
                    held_auth_chunk = None
                    inline_auth_error = None
                    attempt_progress = False
                    while not queue.empty():  # drop replayed history
                        queue.get_nowait()
                loaded = session_id is not None
                if auth_attempt > 0 and state.had_progress and not loaded:
                    # Never start a blank session after tools already ran;
                    # replaying the original prompt could duplicate side effects.
                    yield TurnError(f"{self.name}: {state.last_auth_error or 'UNAUTHENTICATED'}")
                    return
                if auth_attempt > 0 and loaded and state.use_continuation:
                    prompt = _AUTH_RETRY_PROMPT
                else:
                    prompt = req.prompt
                    # ACP has no system prompt: a new session gets the persona inline,
                    # and so does a reloaded one whose persona was edited since.
                    persona = req.persona_changed
                    if session_id is None:
                        session = await rpc.request(
                            "session/new", {"cwd": req.cwd, "mcpServers": mcp}
                        )
                        session_id = session["sessionId"]
                        prompt = req.fresh_prompt()
                        persona = True
                    if persona and req.system_prompt:
                        prompt = f"<instructions>\n{req.system_prompt}\n</instructions>\n\n{prompt}"
                    elif loaded and req.memory_update:
                        prompt = (
                            f"<memory_update>\n{req.memory_update}\n</memory_update>\n\n{prompt}"
                        )
                if self.session_catalog:
                    await self._select(rpc, session_id, session, req)
                state.last_session_id = session_id
                if session_id != state.last_yielded_sid:
                    state.last_yielded_sid = session_id
                    yield SessionId(session_id)
                prompt_task = asyncio.create_task(
                    rpc.request(
                        "session/prompt",
                        {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
                    )
                )
                if not (loaded and await _stale_session(prompt_task, queue, control)):
                    break
                # A session saved under another account or provider can be
                # stuck on a model this one cannot create (ZCode: "Select a
                # model before continuing"); start over in a fresh session.
                log.warning("%s: resumed session %s failed, starting fresh", self.name, session_id)
                resume = None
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
                try:
                    result = prompt_task.result() or {}
                except Exception as exc:
                    progressed = state.had_progress or attempt_progress
                    if (
                        not cancelled
                        and not control.interrupted.is_set()
                        and auth_attempt < _MAX_AUTH_RETRIES
                        and _is_auth_error_text(str(exc))
                        and ((can_load and session_id is not None) or not progressed)
                    ):
                        state.had_progress = progressed
                        state.last_auth_error = str(exc)
                        state.retry_resume = session_id if (can_load and session_id) else req.resume
                        state.use_continuation = progressed
                        state.retry_auth = True
                        break
                    raise
                if isinstance(result.get("usage"), dict):
                    tokens = result["usage"]
                    yield Usage(
                        input_tokens=_int(tokens.get("inputTokens")),
                        output_tokens=_int(tokens.get("outputTokens")),
                        cache_read_tokens=_int(tokens.get("cachedReadTokens")),
                        cache_creation_tokens=_int(tokens.get("cachedWriteTokens")),
                    )
                stop = result.get("stopReason")
                if stop == "cancelled" or cancelled:
                    yield TurnError("interrupted", interrupted=True)
                    return
                if inline_auth_error is not None:
                    progressed = state.had_progress or attempt_progress
                    if (
                        not control.interrupted.is_set()
                        and auth_attempt < _MAX_AUTH_RETRIES
                        and ((can_load and session_id is not None) or not progressed)
                    ):
                        state.had_progress = progressed
                        state.last_auth_error = inline_auth_error
                        state.retry_resume = session_id if (can_load and session_id) else None
                        state.use_continuation = True
                        state.retry_auth = True
                        break
                    yield TurnError(f"{self.name}: {inline_auth_error}")
                    return
                if stop in ("refusal",):
                    yield TurnError(f"agent stopped: {stop}")
                    return
                state.all_text.extend(text)
                yield TurnDone("".join(state.all_text))
                return
        finally:
            if prompt_task and not prompt_task.done():
                prompt_task.cancel()
            await rpc.close()

        if state.retry_auth:
            state.all_text.extend(text)
            for tid in list(open_tools):
                open_tools.discard(tid)
                yield ToolFinished(tid, False, "认证令牌过期，正在重启连接并继续执行")


@dataclass
class _TurnState:
    """Mutable cross-attempt state for :meth:`AcpDriver.run`."""

    all_text: list[str] = field(default_factory=list)
    had_progress: bool = False
    last_yielded_sid: str | None = None
    last_session_id: str | None = None
    retry_resume: str | None = None
    use_continuation: bool = False
    last_auth_error: str | None = None
    retry_auth: bool = False


_SETUP_ERRORS = ("CONFIGURATION_ERROR", "Select a model")
_MAX_AUTH_RETRIES = 1
_AUTH_RETRY_PROMPT = (
    "上一轮因认证令牌过期中断（401 UNAUTHENTICATED），"
    "请直接基于当前会话已完成的步骤继续完成未竟任务，不要重复已成功执行的步骤。"
)
_INLINE_AUTH_ERROR_RE = re.compile(
    r"^\s*⚠\s*(?:[^\n]*\b)?UNAUTHENTICATED\b[^\n]*(?:401|invalid authentication credentials)",
    re.IGNORECASE,
)


def _extract_inline_auth_error(chunk: str) -> str | None:
    """Extracts the error text from an inline ``⚠ UNAUTHENTICATED (code 401)`` chunk."""
    if not _INLINE_AUTH_ERROR_RE.match(chunk):
        return None
    return chunk.strip().lstrip("⚠").strip()


def _is_auth_error_text(text: str) -> bool:
    """Whether an RPC/exception message indicates a 401 OAuth authentication failure."""
    upper = text.upper()
    return "UNAUTHENTICATED" in upper and ("401" in upper or "AUTHENTICATION CREDENTIALS" in upper)


async def _stale_session(task: asyncio.Task, queue: asyncio.Queue, control: TurnControl) -> bool:
    """Whether a resumed session's prompt failed on model setup before doing anything.

    Waits until the prompt finishes, streams its first event or is interrupted;
    events stay queued for the caller.
    """
    while not task.done() and queue.empty() and not control.interrupted.is_set():
        await asyncio.wait({task}, timeout=0.05)
    if not task.done() or task.cancelled() or not queue.empty():
        return False
    exc = task.exception()
    return exc is not None and any(m in str(exc) for m in _SETUP_ERRORS)


def _match_offered(role: str, value: str, offered: list[str]) -> str | None:
    r"""Matches a saved option value against the session's offered values.

    ZCode encodes model ids as ``<provider>\<modelId>``, and the provider
    prefix changes between legacy ``builtin:`` and ``account:`` ids or when a
    bot switches between Z.ai and BigModel accounts. Fall back to matching the
    ``<modelId>`` suffix when that identifies a single offered option.
    """
    if value in offered:
        return value
    if role != "model" or "\\" not in value:
        return None
    req_provider, req_model = value.rsplit("\\", 1)
    matches = [cand for cand in offered if "\\" in cand and cand.rsplit("\\", 1)[1] == req_model]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1 and req_provider.startswith(("account:", "builtin:")):
        official = [cand for cand in matches if cand.startswith(("account:", "builtin:"))]
        if len(official) == 1:
            return official[0]
    return None


def _int(value: object) -> int | None:
    """Reads a token count an agent reported, ignoring junk."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def known_acp_drivers() -> list[AcpDriver]:
    """Returns drivers for the ACP agents team-bot knows how to launch."""
    return [AcpDriver(**a) for a in _known_agents()]


def zcode_driver() -> AcpDriver:
    """A fresh ZCode driver, for when its CLI was installed after startup."""
    return next(AcpDriver(**a) for a in _known_agents() if a["name"] == "zcode")
