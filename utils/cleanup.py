"""Temporary file and orphan directory cleanup utilities."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def cleanup_job_directory(job_dir: Path | None) -> None:
    """Safely remove a single download job's temporary directory."""
    if job_dir is None:
        return
    try:
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
            logger.debug("Cleaned temporary job directory: %s", job_dir)
    except Exception as exc:
        logger.warning("Failed to clean job directory %s: %s", job_dir, exc)


def cleanup_stale_temp_dirs(temp_root: Path, max_age_minutes: int = 30) -> int:
    """Remove abandoned temporary job directories older than max_age_minutes."""
    if not temp_root.exists():
        return 0
    cutoff = time.time() - (max(1, max_age_minutes) * 60)
    removed = 0
    for child in temp_root.iterdir():
        try:
            mtime = child.stat().st_mtime
            if mtime < cutoff:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
                removed += 1
        except Exception as exc:
            logger.warning("Failed removing stale temp item %s: %s", child, exc)
    if removed:
        logger.info("Swept %d stale temporary items from %s", removed, temp_root)
    return removed
