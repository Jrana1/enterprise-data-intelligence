"""In-process per-user rate and concurrency limits for expensive endpoints.

Per replica, which bounds model cost and memory per user on each instance. A shared limiter
(e.g. Redis or API Management) is needed for exact limits across replicas.
"""

import itertools
import math
import threading
import time
from collections import deque


class RateLimitExceededError(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("rate limit exceeded")
        self.retry_after_seconds = retry_after_seconds


class Lease:
    """One in-flight request; release() is idempotent."""

    def __init__(self, limiter: "UserRateLimiter", key: str, token: int) -> None:
        self._limiter = limiter
        self._key = key
        self._token = token
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._limiter._release(self._key, self._token)


class UserRateLimiter:
    """Sliding-window request rate plus a cap on concurrent requests per key.

    Leases expire after ``lease_seconds`` so a request whose response was never consumed (client
    gone before streaming started) cannot hold a slot forever.
    """

    def __init__(
        self,
        *,
        requests_per_minute: int,
        max_concurrent: int,
        window_seconds: float = 60.0,
        lease_seconds: float = 600.0,
    ) -> None:
        self._limit = requests_per_minute
        self._max_concurrent = max_concurrent
        self._window = window_seconds
        self._lease_seconds = lease_seconds
        self._requests: dict[str, deque[float]] = {}
        self._active: dict[str, dict[int, float]] = {}
        self._tokens = itertools.count()
        self._lock = threading.Lock()

    def acquire(self, key: str) -> Lease:
        now = time.monotonic()
        with self._lock:
            recent = self._requests.setdefault(key, deque())
            while recent and now - recent[0] >= self._window:
                recent.popleft()
            if len(recent) >= self._limit:
                retry_after = math.ceil(self._window - (now - recent[0]))
                raise RateLimitExceededError(max(retry_after, 1))
            active = self._active.setdefault(key, {})
            for token in [
                t for t, started in active.items() if now - started >= self._lease_seconds
            ]:
                del active[token]
            if len(active) >= self._max_concurrent:
                raise RateLimitExceededError(1)
            recent.append(now)
            token = next(self._tokens)
            active[token] = now
            self._prune(now)
        return Lease(self, key, token)

    def _release(self, key: str, token: int) -> None:
        with self._lock:
            active = self._active.get(key)
            if active is not None:
                active.pop(token, None)
                if not active:
                    del self._active[key]

    def _prune(self, now: float) -> None:
        # Bound memory: forget users without recent requests or active leases.
        if len(self._requests) < 1024:
            return
        for key in [k for k, q in self._requests.items() if not q or now - q[-1] >= self._window]:
            if not self._active.get(key):
                self._requests.pop(key, None)
                self._active.pop(key, None)
