"""Per-client limit on failed token attempts.

Only failures are counted. A client that reaches `max_failures` inside
`window` seconds is blocked until its oldest counted failure ages out, and
while blocked even a correct token is refused (otherwise the limit would not
slow down guessing). Successful requests never touch the counters.
State is in memory, so a restart clears it.
"""

import math
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict


class FailureLimiter:
    def __init__(self, max_failures: int, window: float, clock: Callable[[], float] = time.monotonic):
        self.max_failures = max_failures
        self.window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: Dict[str, Deque[float]] = {}

    def _prune(self, key: str, now: float) -> Deque[float]:
        q = self._failures.get(key)
        if q is None:
            return deque()
        while q and now - q[0] >= self.window:
            q.popleft()
        if not q:
            del self._failures[key]
        return q

    def retry_after(self, key: str) -> int:
        """Seconds until `key` may try again; 0 if it is not blocked."""
        if self.max_failures <= 0:
            return 0
        with self._lock:
            now = self._clock()
            q = self._prune(key, now)
            if len(q) < self.max_failures:
                return 0
            return max(1, math.ceil(q[0] + self.window - now))

    def record_failure(self, key: str) -> bool:
        """Count a failure. Returns True if this one tripped the limit."""
        if self.max_failures <= 0:
            return False
        with self._lock:
            now = self._clock()
            q = self._prune(key, now)
            q = self._failures.setdefault(key, q if q else deque())
            q.append(now)
            return len(q) == self.max_failures
