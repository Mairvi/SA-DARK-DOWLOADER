"""Download queue manager, concurrency semaphore, and active job cancellation registry."""

from __future__ import annotations

import asyncio
import secrets
import threading
import time
from dataclasses import dataclass, field

from services.downloader import MediaInfo


class QueueFullError(Exception):
    """Raised when a user already has the maximum allowed concurrent downloads."""


@dataclass
class PendingSelection:
    token: str
    user_id: int
    media_info: MediaInfo
    created_at: float = field(default_factory=time.monotonic)


@dataclass
class ActiveJob:
    user_id: int
    url: str
    quality_key: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    task: asyncio.Task | None = None
    status: str = "queued"  # "queued" | "downloading" | "uploading"
    created_at: float = field(default_factory=time.monotonic)


class QueueManager:
    """Coordinates global download concurrency, pending link selections, and /cancel."""

    def __init__(
        self,
        max_concurrent_downloads: int = 3,
        max_active_per_user: int = 1,
        selection_ttl_seconds: int = 900,
    ) -> None:
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent_downloads))
        self._max_active_per_user = max(1, max_active_per_user)
        self._selection_ttl = max(60, selection_ttl_seconds)
        self._pending: dict[str, PendingSelection] = {}
        self._active_jobs: dict[int, list[ActiveJob]] = {}
        self._waiting_count = 0
        self._lock = asyncio.Lock()

    @property
    def semaphore(self) -> asyncio.Semaphore:
        return self._semaphore

    @property
    def active_count(self) -> int:
        return sum(len(jobs) for jobs in self._active_jobs.values())

    @property
    def waiting_count(self) -> int:
        return self._waiting_count

    def increment_waiting(self) -> int:
        self._waiting_count += 1
        return self._waiting_count

    def decrement_waiting(self) -> None:
        self._waiting_count = max(0, self._waiting_count - 1)

    async def store_selection(self, user_id: int, media_info: MediaInfo) -> str:
        """Store extracted MediaInfo under a short callback-safe token."""
        async with self._lock:
            self._purge_expired_selections()
            token = secrets.token_hex(4)
            while token in self._pending:
                token = secrets.token_hex(4)
            self._pending[token] = PendingSelection(
                token=token,
                user_id=user_id,
                media_info=media_info,
            )
            return token

    async def get_selection(self, token: str, user_id: int) -> PendingSelection | None:
        """Retrieve a pending selection if it belongs to user_id and has not expired."""
        async with self._lock:
            self._purge_expired_selections()
            item = self._pending.get(token)
            if item is None or item.user_id != user_id:
                return None
            return item

    async def remove_selection(self, token: str) -> None:
        async with self._lock:
            self._pending.pop(token, None)

    async def register_job(self, user_id: int, url: str, quality_key: str) -> ActiveJob:
        """Register a new download job for user_id, enforcing per-user concurrency limits."""
        async with self._lock:
            existing = self._active_jobs.get(user_id, [])
            if len(existing) >= self._max_active_per_user:
                raise QueueFullError(
                    "You already have an active download in progress. "
                    "Wait for it to finish or send /cancel to stop it."
                )
            job = ActiveJob(user_id=user_id, url=url, quality_key=quality_key)
            self._active_jobs.setdefault(user_id, []).append(job)
            return job

    async def unregister_job(self, job: ActiveJob) -> None:
        async with self._lock:
            jobs = self._active_jobs.get(job.user_id)
            if not jobs:
                return
            self._active_jobs[job.user_id] = [j for j in jobs if j is not job]
            if not self._active_jobs[job.user_id]:
                del self._active_jobs[job.user_id]

    async def has_active_job(self, user_id: int) -> bool:
        async with self._lock:
            return bool(self._active_jobs.get(user_id))

    async def cancel_user_jobs(self, user_id: int) -> int:
        """Cancel all active jobs for a user, signaling worker threads immediately."""
        async with self._lock:
            jobs = list(self._active_jobs.get(user_id, []))
        cancelled = 0
        for job in jobs:
            job.cancel_event.set()
            if job.task and not job.task.done():
                job.task.cancel()
            cancelled += 1
        return cancelled

    def _purge_expired_selections(self) -> None:
        now = time.monotonic()
        expired = [
            tok
            for tok, sel in self._pending.items()
            if (now - sel.created_at) > self._selection_ttl
        ]
        for tok in expired:
            del self._pending[tok]
