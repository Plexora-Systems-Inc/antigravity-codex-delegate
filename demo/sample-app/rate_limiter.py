"""Small in-memory sliding-window rate limiter."""

import time
from collections import defaultdict, deque
from typing import Callable


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int, window_sec: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_requests = max_requests
        self.window_sec = window_sec
        self.clock = clock
        self._requests = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque:
        requests = self._requests[key]
        while requests and requests[0] < now - self.window_sec:
            requests.popleft()
        return requests

    def allow(self, key: str) -> bool:
        now = self.clock()
        requests = self._prune(key, now)
        if len(requests) >= self.max_requests:
            return False
        requests.append(now)
        return True

    def remaining(self, key: str) -> int:
        requests = self._prune(key, self.clock())
        return max(0, self.max_requests - len(requests))
