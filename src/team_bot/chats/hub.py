"""Fan-out of realtime events to users' WebSocket connections."""

import asyncio
import contextlib
import json
import logging
import threading
from collections import defaultdict
from collections.abc import Iterable

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class Hub:
    """Delivers JSON events to every open connection of the given users.

    ``publish`` is thread-safe, so synchronous route handlers (which run in a
    worker thread) can call it directly.
    """

    def __init__(self) -> None:
        """Creates an empty hub; ``bind`` it to the server loop on startup."""
        self._queues: dict[int, set[asyncio.Queue]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self.listeners: list = []

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Sets the event loop that owns the connections."""
        self._loop = loop

    def publish(self, user_ids: Iterable[int], event: dict) -> None:
        """Queues ``event`` for each user's connections."""
        if self._loop is None:
            return
        data = json.dumps(event, ensure_ascii=False, default=str)
        with self._lock:
            queues = [q for uid in set(user_ids) for q in self._queues.get(uid, ())]
        for q in queues:
            self._call(_offer, q, data)

    def message_created(self, session, msg) -> None:
        """Runs listeners (e.g. Web Push) for a newly persisted message.

        Listener failures are logged and never affect the sender.
        """
        for listener in self.listeners:
            try:
                listener(session, msg)
            except Exception:  # noqa: BLE001
                logger.exception("Message listener failed")

    def online(self, user_id: int) -> bool:
        """Whether the user has at least one open connection."""
        with self._lock:
            return bool(self._queues.get(user_id))

    def _call(self, fn, *args) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            fn(*args)
        else:
            self._loop.call_soon_threadsafe(fn, *args)

    async def serve(self, user_id: int, ws: WebSocket) -> None:
        """Pumps events to an accepted socket until it closes."""
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)
        send_lock = asyncio.Lock()
        with self._lock:
            self._queues[user_id].add(queue)

        async def send_text(payload: str) -> None:
            async with send_lock:
                await asyncio.wait_for(ws.send_text(payload), timeout=15.0)

        async def pump() -> None:
            try:
                while True:
                    await send_text(await queue.get())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - writer failed; unblock reader
                logger.debug("ws send failed for user=%s: %r", user_id, exc)
                with contextlib.suppress(Exception):
                    await ws.close()

        sender = asyncio.create_task(pump())
        try:
            while True:
                msg = await ws.receive_text()
                if msg == "ping":
                    await send_text('{"type":"pong"}')
        except Exception as exc:  # noqa: BLE001 - any receive failure means the client is gone
            logger.debug("ws closed for user=%s: %r", user_id, exc)
        finally:
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await sender
            with self._lock:
                self._queues[user_id].discard(queue)
                if not self._queues[user_id]:
                    del self._queues[user_id]


def _offer(queue: asyncio.Queue, data: str) -> None:
    """Enqueues without blocking, dropping events for a stalled client."""
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(data)
