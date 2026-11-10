"""Minimal line-delimited JSON-RPC client over a subprocess's stdio.

Used by the codex (``codex app-server``) and ACP drivers. Both peers may send
requests; incoming requests are dispatched to registered handlers and their
return values sent back as results.
"""

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

RequestHandler = Callable[[dict], Awaitable[Any]]
NotificationHandler = Callable[[str, dict], Awaitable[None] | None]


class JsonRpcError(Exception):
    """An error response from the peer."""

    def __init__(self, error: dict) -> None:
        """Wraps the peer's ``error`` object."""
        super().__init__(error.get("message", "json-rpc error"))
        self.error = error


class JsonRpcProcess:
    """A subprocess speaking newline-delimited JSON-RPC on stdin/stdout.

    Args:
        argv: Command line to launch.
        cwd: Working directory.
        env: Extra environment variables merged over ``os.environ``.
        version: Value of the ``jsonrpc`` field; ``None`` omits it (codex).
        on_stderr: Optional callback for each stderr line.
    """

    def __init__(
        self,
        argv: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        version: str | None = "2.0",
        on_stderr: Callable[[str], None] | None = None,
    ) -> None:
        """Stores launch parameters; call :meth:`start` to spawn."""
        self.argv = argv
        self.cwd = cwd
        self.env = env or {}
        self.version = version
        self.on_stderr = on_stderr
        self._proc: asyncio.subprocess.Process | None = None
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._request_handlers: dict[str, RequestHandler] = {}
        self._notification_handler: NotificationHandler | None = None
        self._tasks: list[asyncio.Task] = []
        self._write_lock = asyncio.Lock()
        self.closed = asyncio.Event()

    def on_request(self, method: str, handler: RequestHandler) -> None:
        """Registers a handler for requests the peer sends us."""
        self._request_handlers[method] = handler

    def on_notification(self, handler: NotificationHandler) -> None:
        """Registers the handler receiving every notification."""
        self._notification_handler = handler

    async def start(self) -> None:
        """Launches the process and starts the reader loops."""
        self._proc = await asyncio.create_subprocess_exec(
            *self.argv,
            cwd=self.cwd,
            env={**os.environ, **self.env},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
        )
        self._tasks.append(asyncio.create_task(self._read_stdout()))
        self._tasks.append(asyncio.create_task(self._read_stderr()))

    async def request(self, method: str, params: Any = None) -> Any:
        """Sends a request and waits for its result.

        Raises:
            JsonRpcError: The peer answered with an error.
            ConnectionError: The process exited before answering.
        """
        self._next_id += 1
        msg_id = self._next_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = fut
        await self._send({"id": msg_id, "method": method, "params": params})
        return await fut

    async def notify(self, method: str, params: Any = None) -> None:
        """Sends a notification (no response expected)."""
        msg: dict[str, Any] = {"method": method}
        if params is not None:
            msg["params"] = params
        await self._send(msg)

    async def close(self) -> None:
        """Terminates the process and stops the reader loops."""
        proc = self._proc
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        for task in self._tasks:
            task.cancel()
        self._fail_pending(ConnectionError("process closed"))
        self.closed.set()

    async def _send(self, msg: dict) -> None:
        if self.version is not None:
            msg = {"jsonrpc": self.version, **msg}
        if self._proc is None or self._proc.stdin is None:
            raise ConnectionError("process not started")
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode()
        async with self._write_lock:
            self._proc.stdin.write(data)
            await self._proc.stdin.drain()

    def _fail_pending(self, exc: Exception) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def _read_stdout(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while line := await self._proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    log.debug("non-json stdout: %r", line[:200])
                    continue
                await self._dispatch(msg)
        finally:
            self._fail_pending(ConnectionError("process exited"))
            self.closed.set()

    async def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        while line := await self._proc.stderr.readline():
            if self.on_stderr:
                self.on_stderr(line.decode(errors="replace").rstrip())

    async def _dispatch(self, msg: dict) -> None:
        if "method" in msg and "id" in msg:
            self._tasks.append(asyncio.create_task(self._answer(msg)))
        elif "method" in msg:
            if self._notification_handler:
                res = self._notification_handler(msg["method"], msg.get("params") or {})
                if asyncio.iscoroutine(res):
                    await res
        elif "id" in msg:
            fut = self._pending.pop(msg["id"], None)
            if fut and not fut.done():
                if "error" in msg:
                    fut.set_exception(JsonRpcError(msg["error"]))
                else:
                    fut.set_result(msg.get("result"))

    async def _answer(self, msg: dict) -> None:
        handler = self._request_handlers.get(msg["method"])
        try:
            if handler is None:
                raise LookupError(f"method not found: {msg['method']}")
            result = await handler(msg.get("params") or {})
            await self._send({"id": msg["id"], "result": result})
        except Exception as exc:  # noqa: BLE001 - errors are reported to the peer
            code = -32601 if isinstance(exc, LookupError) else -32603
            with contextlib.suppress(Exception):
                await self._send({"id": msg["id"], "error": {"code": code, "message": str(exc)}})
