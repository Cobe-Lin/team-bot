"""In-memory throttling of failed logins."""

import threading
import time
from collections import defaultdict, deque


class LoginLimiter:
    """Counts failed logins per key within a sliding window.

    State lives in process memory, which suits the single-process server; a
    restart forgets it.

    Args:
        limit: Failures allowed per window before further attempts are refused.
        window: Window length in seconds.
    """

    def __init__(self, limit: int, window: float = 15 * 60) -> None:
        """Creates an empty limiter."""
        self.limit = limit
        self.window = window
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        """Whether ``key`` has used up its failures for the current window."""
        if self.limit <= 0:
            return False
        with self._lock:
            return len(self._prune(key)) >= self.limit

    def fail(self, key: str) -> None:
        """Records one failed attempt."""
        with self._lock:
            self._prune(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        """Forgets failures after a successful login."""
        with self._lock:
            self._failures.pop(key, None)

    def _prune(self, key: str) -> deque[float]:
        stamps = self._failures[key]
        cutoff = time.monotonic() - self.window
        while stamps and stamps[0] < cutoff:
            stamps.popleft()
        return stamps
