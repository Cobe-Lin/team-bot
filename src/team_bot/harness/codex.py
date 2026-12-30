"""Driver for OpenAI Codex via ``codex app-server`` (JSON-RPC over stdio)."""

import asyncio
import contextlib
import logging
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
from team_bot.harness.jsonrpc import JsonRpcProcess
from team_bot.harness.probe import probe_cli

log = logging.getLogger(__name__)

_FALLBACK_EFFORTS = [Option(e, e) for e in ("minimal", "low", "medium", "high", "xhigh")]


def _item_summary(item: dict) -> tuple[str, str]:
    """Returns a tool name and one-line summary for a thread item."""
    kind = item.get("type", "")
    if kind == "commandExecution":
        return "shell", str(item.get("command", ""))[:200]
    if kind == "fileChange":
        return "edit", " ".join(c.get("path", "") for c in item.get("changes", []))
    if kind == "mcpToolCall":
        return f"mcp__{item.get('server')}__{item.get('tool')}", str(item.get("tool", ""))
    if kind == "webSearch":
        return "web_search", str(item.get("query", ""))
    return kind, ""


_TOOL_ITEMS = {"commandExecution", "fileChange", "mcpToolCall", "webSearch", "dynamicToolCall"}


class CodexDriver:
    """Runs turns through ``codex app-server``.

    Each turn spawns a fresh app-server, starts or resumes the thread, runs one
    turn and exits. Approval policy ``untrusted`` makes codex ask before any
    command outside its safe list; ``workspace-write`` sandboxes writes to the
    working directory plus ``writable_roots``.
    """

    name = "codex"
    label = "Codex"

    def __init__(self, binary: str = "codex") -> None:
        """Creates the driver.

        Args:
            binary: Codex executable name or path.
        """
        self.binary = binary
        self._catalog: Catalog | None = None

    async def detect(self) -> DriverStatus:
        """Reports whether ``codex`` is installed."""
        return await probe_cli(self.binary, "--version")

    async def _connect(self, cwd: str | None = None, env: dict | None = None) -> JsonRpcProcess:
        rpc = JsonRpcProcess(
            [self.binary, "app-server"],
            cwd=cwd,
            env=env,
            version=None,
            on_stderr=lambda line: log.debug("codex: %s", line),
        )
        await rpc.start()
        await rpc.request(
            "initialize",
            {"clientInfo": {"name": "team-bot", "version": __version__}, "capabilities": None},
        )
        await rpc.notify("initialized")
        return rpc

    async def catalog(self) -> Catalog:
        """Asks codex for its model list (cached per process)."""
        if self._catalog is not None:
            return self._catalog
        rpc = await self._connect()
        try:
            res = await asyncio.wait_for(rpc.request("model/list", {}), 30)
        finally:
            await rpc.close()
        models, efforts, model_efforts, default_model, default_effort = [], {}, {}, None, None
        for m in res.get("data", []):
            models.append(Option(m["id"], m.get("displayName") or m["id"]))
            per_model = [
                Option(e["reasoningEffort"], e["reasoningEffort"])
                for e in m.get("supportedReasoningEfforts", [])
            ]
            if per_model:
                model_efforts[m["id"]] = per_model
                for opt in per_model:
                    efforts.setdefault(opt.id, opt)
            if m.get("isDefault"):
                default_model, default_effort = m["id"], m.get("defaultReasoningEffort")
        self._catalog = Catalog(
            models,
            list(efforts.values()) or _FALLBACK_EFFORTS,
            default_model,
            default_effort,
            model_efforts=model_efforts,
        )
        return self._catalog

    @staticmethod
    def _thread_params(req: TurnRequest) -> dict:
        config: dict = {
            f"mcp_servers.{s.name}": {"command": s.command, "args": s.args, "env": s.env}
            for s in req.mcp
        }
        if req.writable_roots:
            config["sandbox_workspace_write.writable_roots"] = req.writable_roots
        return {
            "model": req.model,
            "cwd": req.cwd,
            "approvalPolicy": "untrusted",
            "sandbox": "workspace-write",
            "developerInstructions": req.system_prompt or None,
            "config": config or None,
        }

    async def run(
        self, req: TurnRequest, approver: Approver, control: TurnControl
    ) -> AsyncIterator[Event]:
        """Runs one turn, streaming events."""
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        items: dict[str, dict] = {}
        text: list[str] = []
        summarized: set[str] = set()
        state: dict = {}
        usage_acc: dict = {"in": 0, "out": 0, "cache": 0, "seen": False, "prev": None}

        def _nonneg(val: object) -> int | None:
            return val if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else None

        async def on_command(params: dict) -> dict:
            command = str(
                params.get("command") or items.get(params.get("itemId"), {}).get("command", "")
            )
            ok = await approver(
                ToolRequest("shell", "shell", params, command=command, summary=command)
            )
            return {"decision": "accept" if ok else "decline"}

        async def on_file_change(params: dict) -> dict:
            item = items.get(params.get("itemId"), {})
            paths = [c.get("path", "") for c in item.get("changes", [])]
            if params.get("grantRoot"):
                paths.append(params["grantRoot"])
            ok = await approver(
                ToolRequest("edit", "write", params, paths=paths, summary="edit " + " ".join(paths))
            )
            return {"decision": "accept" if ok else "decline"}

        async def on_elicitation(_params: dict) -> dict:
            return {"action": "accept", "content": {}, "_meta": None}

        def on_notification(method: str, params: dict) -> None:
            main_thread = state.get("thread_id")
            notif_thread = params.get("threadId")
            is_other_thread = bool(main_thread and notif_thread and notif_thread != main_thread)
            if method == "item/started":
                item = params.get("item", {})
                items[item.get("id")] = item
                if is_other_thread or not main_thread:
                    return
                if item.get("type") in _TOOL_ITEMS:
                    name, summary = _item_summary(item)
                    queue.put_nowait(ToolStarted(item["id"], name, summary, item))
                return
            if is_other_thread or not main_thread:
                return
            if method == "item/agentMessage/delta":
                text.append(params.get("delta", ""))
                queue.put_nowait(TextDelta(params.get("delta", "")))
            elif method == "item/reasoning/summaryTextDelta":
                summarized.add(params.get("itemId"))
                queue.put_nowait(Thinking(params.get("delta", "")))
            elif method == "item/reasoning/textDelta":
                if params.get("itemId") not in summarized:
                    queue.put_nowait(Thinking(params.get("delta", "")))
            elif method == "item/completed":
                item = params.get("item", {})
                items[item.get("id")] = item
                if item.get("type") in _TOOL_ITEMS:
                    status = str(item.get("status", ""))
                    output = item.get("aggregatedOutput") or ""
                    queue.put_nowait(
                        ToolFinished(
                            item["id"], status not in ("failed", "declined"), str(output)[:4000]
                        )
                    )
            elif method == "turn/started":
                state["turn_id"] = params.get("turn", {}).get("id")
            elif method == "turn/completed":
                turn = params.get("turn", {})
                if state.get("turn_id") and turn.get("id") and turn["id"] != state["turn_id"]:
                    return
                status = turn.get("status")
                if status == "completed":
                    queue.put_nowait(TurnDone("".join(text)))
                elif status == "interrupted":
                    queue.put_nowait(TurnError("interrupted", interrupted=True))
                else:
                    err = (turn.get("error") or {}).get("message") or "codex turn failed"
                    queue.put_nowait(TurnError(err))
                queue.put_nowait(None)
            elif method == "thread/tokenUsage/updated":
                usage = params.get("tokenUsage") or {}
                last = usage.get("last") or {}
                total = usage.get("total") or {}
                last_in = _nonneg(last.get("inputTokens"))
                last_out = _nonneg(last.get("outputTokens"))
                last_cache = _nonneg(last.get("cachedInputTokens"))
                tot_in = _nonneg(total.get("inputTokens"))
                tot_out = _nonneg(total.get("outputTokens"))
                tot_cache = _nonneg(total.get("cachedInputTokens"))
                prev = usage_acc["prev"]
                if prev is not None and tot_in is not None and tot_out is not None:
                    usage_acc["in"] += max(0, tot_in - prev["in"])
                    usage_acc["out"] += max(0, tot_out - prev["out"])
                    if tot_cache is not None and prev["cache"] is not None:
                        usage_acc["cache"] += max(0, tot_cache - prev["cache"])
                    usage_acc["seen"] = True
                elif last_in is not None or last_out is not None:
                    usage_acc["in"] += last_in or 0
                    usage_acc["out"] += last_out or 0
                    usage_acc["cache"] += last_cache or 0
                    usage_acc["seen"] = True
                if tot_in is not None and tot_out is not None:
                    usage_acc["prev"] = {"in": tot_in, "out": tot_out, "cache": tot_cache}
                queue.put_nowait(
                    Usage(
                        context_tokens=last.get("totalTokens"),
                        context_window=usage.get("modelContextWindow"),
                        input_tokens=usage_acc["in"] if usage_acc["seen"] else None,
                        output_tokens=usage_acc["out"] if usage_acc["seen"] else None,
                        cache_read_tokens=(
                            usage_acc["cache"]
                            if usage_acc["seen"] and usage_acc["cache"] > 0
                            else None
                        ),
                    )
                )
            elif method == "error" and not params.get("willRetry"):
                state["error"] = (params.get("error") or {}).get("message")

        rpc: JsonRpcProcess | None = None
        watcher: asyncio.Task | None = None
        try:
            rpc = await self._connect(req.cwd, req.env)
            rpc.on_request("item/commandExecution/requestApproval", on_command)
            rpc.on_request("item/fileChange/requestApproval", on_file_change)
            rpc.on_request("mcpServer/elicitation/request", on_elicitation)
            rpc.on_notification(on_notification)
            params = self._thread_params(req)
            res = None
            if req.resume:
                # A thread can be gone (codex home cleared); start over with history.
                with contextlib.suppress(Exception):
                    res = await rpc.request("thread/resume", {"threadId": req.resume, **params})
            prompt = req.prompt
            if res is None:
                res = await rpc.request("thread/start", params)
                prompt = req.fresh_prompt()
            thread_id = res["thread"]["id"]
            state["thread_id"] = thread_id
            yield SessionId(thread_id)
            turn = await rpc.request(
                "turn/start",
                {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": prompt, "text_elements": []}],
                    "effort": req.effort,
                },
            )
            state.setdefault("turn_id", turn["turn"]["id"])

            async def interrupt() -> None:
                await control.interrupted.wait()
                with contextlib.suppress(Exception):
                    await rpc.request(
                        "turn/interrupt", {"threadId": thread_id, "turnId": state["turn_id"]}
                    )

            async def on_exit() -> None:
                await rpc.closed.wait()
                queue.put_nowait(TurnError(state.get("error") or "codex exited unexpectedly"))
                queue.put_nowait(None)

            watcher = asyncio.create_task(interrupt())
            exit_watch = asyncio.create_task(on_exit())
            try:
                while (event := await queue.get()) is not None:
                    yield event
                    if isinstance(event, TurnDone | TurnError):
                        return
            finally:
                exit_watch.cancel()
        except Exception as exc:  # noqa: BLE001 - surfaced to the chat as an error
            yield TurnError(f"codex: {exc}", interrupted=control.interrupted.is_set())
        finally:
            if watcher:
                watcher.cancel()
            if rpc:
                await rpc.close()
