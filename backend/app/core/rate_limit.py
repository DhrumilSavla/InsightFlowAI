"""Simple in-process sliding-window rate limiter.

Adequate for a single API instance. For multi-instance deployments, swap the storage for Redis
(the interface is intentionally tiny so that is a contained change).
"""

import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Request

from app.core.config import settings
from app.core.exceptions import RateLimitError


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self.enabled = True

    def hit(self, key: str, limit: int, window_seconds: int = 60) -> bool:
        if not self.enabled:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_seconds:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def rate_limit_user(scope: str, limit: int | None = None):
    """Per-user limit for authenticated, resource-intensive endpoints."""
    from app.core.dependencies import get_current_user  # local import avoids a cycle

    def _dep(user=Depends(get_current_user)):
        max_hits = limit if limit is not None else settings.RATE_LIMIT_PER_MINUTE
        if not limiter.hit(f"{scope}:user:{user.id}", max_hits):
            raise RateLimitError("Too many requests. Please wait a moment and try again.")

    return Depends(_dep)


def rate_limit_ip(scope: str, limit: int):
    """Per-client-IP limit for unauthenticated endpoints such as login and registration."""

    def _dep(request: Request):
        ip = request.client.host if request.client else "unknown"
        if not limiter.hit(f"{scope}:ip:{ip}", limit):
            raise RateLimitError("Too many attempts. Please wait a minute and try again.")

    return Depends(_dep)
