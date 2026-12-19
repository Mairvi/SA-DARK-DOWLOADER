"""Display formatting utilities for Telegram HTML messages."""

from __future__ import annotations

import html


def escape_html(value: str | None) -> str:
    """Safely escape user or metadata strings for Telegram HTML parse mode."""
    if not value:
        return ""
    return html.escape(str(value), quote=True)


def format_bytes(num_bytes: int | float | None) -> str:
    """Convert byte count into a clean human-readable string."""
    if not num_bytes or num_bytes <= 0:
        return "Unknown"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            if unit in ("B", "KB"):
                return f"{int(round(size))} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"


def format_duration(seconds: int | float | None) -> str:
    """Format duration in seconds into MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "Unknown"
    total = int(round(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def render_progress_bar(percent: float, width: int = 12) -> str:
    """Render a crisp Unicode progress bar for Telegram status messages."""
    clamped = max(0.0, min(100.0, percent))
    filled = int(round((clamped / 100.0) * width))
    empty = max(0, width - filled)
    return f"[{'█' * filled}{'░' * empty}] {clamped:.0f}%"
