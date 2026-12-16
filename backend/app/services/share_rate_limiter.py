"""Process-local bounded sliding-window rate limiter for public dashboard share endpoints."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque

from app.core.exceptions import AppError

_DEFAULT_MAX_BUCKETS = 10_000


class PublicShareRateLimiter:
    """Thread-safe, bounded in-memory sliding-window limiter (single-process only)."""

    def __init__(self, *, max_buckets: int = _DEFAULT_MAX_BUCKETS) -> None:
        self._lock = threading.Lock()
        self._max_buckets = max(1, max_buckets)
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def check_and_record(self, key: str, *, limit_per_minute: int) -> None:
        now = time.monotonic()
        window_start = now - 60.0
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                # Prune stale expired buckets lazily before evicting active LRU keys.
                stale_keys = [k for k, q in self._buckets.items() if not q or q[-1] <= window_start]
                for stale in stale_keys:
                    self._buckets.pop(stale, None)
                while len(self._buckets) >= self._max_buckets:
                    self._buckets.popitem(last=False)
                dq = deque()
                self._buckets[key] = dq
            else:
                self._buckets.move_to_end(key)

            while dq and dq[0] <= window_start:
                dq.popleft()
            if len(dq) >= limit_per_minute:
                raise AppError(
                    "Rate limit exceeded for shared dashboard access; retry shortly.",
                    code="RATE_LIMIT_EXCEEDED",
                    status_code=429,
                )
            dq.append(now)

    def bucket_count(self) -> int:
        with self._lock:
            return len(self._buckets)

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


_PUBLIC_SHARE_RATE_LIMITER = PublicShareRateLimiter()


def get_public_share_rate_limiter() -> PublicShareRateLimiter:
    """Return the process-local public share rate limiter singleton."""
    return _PUBLIC_SHARE_RATE_LIMITER
