"""Per-user rate limit for state-changing requests (sliding one-minute window).

In-memory and per process: with several API replicas each enforces its own limit. That is
adequate as a safety net; production should also enforce a global limit at the gateway.
"""

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable

from app.errors import RateLimited
from app.observability import metrics

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = per_minute
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        if not self._limit:
            return
        now = self._clock()
        hits = self._hits[key]
        while hits and now - hits[0] >= WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= self._limit:
            metrics.RATE_LIMITED.labels("mutations_per_minute").inc()
            retry_after = max(1, math.ceil(WINDOW_SECONDS - (now - hits[0])))
            raise RateLimited(
                f"Too many changes: at most {self._limit} per minute. Try again shortly.",
                retry_after,
            )
        hits.append(now)
        if len(self._hits) > 10_000:  # forget idle users so memory stays bounded
            for idle in [
                k for k, v in self._hits.items() if not v or now - v[-1] >= WINDOW_SECONDS
            ]:
                del self._hits[idle]
