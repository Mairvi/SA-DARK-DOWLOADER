"""URL parsing, platform detection, and security validation helpers."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse


class Platform(str, Enum):
    TIKTOK = "tiktok"
    YOUTUBE = "youtube"


@dataclass(frozen=True)
class DetectedMediaURL:
    platform: Platform
    url: str
    is_short: bool = False


_URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

_TIKTOK_HOSTS = frozenset(
    {
        "tiktok.com",
        "www.tiktok.com",
        "m.tiktok.com",
        "vm.tiktok.com",
        "vt.tiktok.com",
        "lite.tiktok.com",
    }
)

_YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }
)


def extract_first_url(text: str) -> str | None:
    """Extract the first HTTP/HTTPS URL from user message text."""
    if not text:
        return None
    match = _URL_EXTRACT_RE.search(text.strip())
    if not match:
        return None
    return match.group(0).rstrip(".,)!?;:")


def _is_private_or_local_host(hostname: str) -> bool:
    lowered = hostname.lower().strip(".")
    if lowered in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return True
    try:
        ip = ipaddress.ip_address(lowered)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


def detect_supported_url(raw_text: str) -> DetectedMediaURL | None:
    """
    Validate a user-supplied URL and classify it as TikTok or YouTube.
    Rejects non-HTTP(S) schemes, local/private network targets, and unsupported hosts.
    """
    candidate = extract_first_url(raw_text)
    if not candidate or len(candidate) > 1024:
        return None

    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None

    hostname = (parsed.hostname or "").lower().strip(".")
    if not hostname or _is_private_or_local_host(hostname):
        return None

    if hostname in _TIKTOK_HOSTS or hostname.endswith(".tiktok.com"):
        if not parsed.path or parsed.path == "/":
            return None
        return DetectedMediaURL(
            platform=Platform.TIKTOK,
            url=candidate,
            is_short=False,
        )

    if hostname in _YOUTUBE_HOSTS or hostname.endswith(".youtube.com"):
        path_lower = (parsed.path or "").lower()
        is_short = "/shorts/" in path_lower
        if hostname in {"youtu.be", "www.youtu.be"}:
            if len(parsed.path.strip("/")) < 3:
                return None
        else:
            has_video_hint = (
                "/watch" in path_lower
                or "/shorts/" in path_lower
                or "/live/" in path_lower
                or "/embed/" in path_lower
                or "v=" in (parsed.query or "")
            )
            if not has_video_hint:
                return None
        return DetectedMediaURL(
            platform=Platform.YOUTUBE,
            url=candidate,
            is_short=is_short,
        )

    return None
