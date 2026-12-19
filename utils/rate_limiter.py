"""In-memory per-user cooldown rate limiter."""

from __future__ import annotations

import asyncio
import time


class RateLimiter:
    """Async per-user request cooldown limiter to prevent spam and abuse."""

    def __init__(self, cooldown_seconds: int = 10) -> None:
        self._cooldown = max(0, int(cooldown_seconds))
        self._last_request: dict[int, float] = {}
        self._lock = asyncio.Lock()

    async def check_and_consume(self, user_id: int, *, bypass: bool = False) -> float:
        """
        Check whether a user can start a new request.
        Returns 0.0 if allowed (and records the timestamp), or remaining wait seconds.
        """
        if bypass or self._cooldown <= 0:
            return 0.0

        now = time.monotonic()
        async with self._lock:
            self._prune_expired(now)
            last = self._last_request.get(user_id)
            if last is not None:
                elapsed = now - last
                if elapsed < self._cooldown:
                    return round(self._cooldown - elapsed, 1)
            self._last_request[user_id] = now
            return 0.0

    def _prune_expired(self, now: float) -> None:
        if len(self._last_request) < 500:
            return
        cutoff = now - max(self._cooldown * 2, 60)
        stale = [uid for uid, ts in self._last_request.items() if ts < cutoff]
        for uid in stale:
            del self._last_request[uid]
