"""Centralized configuration loader for SAHIL OFFICIAL DOWNLOADER."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _parse_int(env_key: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(env_key, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return max(value, minimum)
    except ValueError:
        return default


def _parse_admin_ids(raw: str) -> tuple[int, ...]:
    ids: list[int] = []
    for chunk in raw.split(","):
        cleaned = chunk.strip()
        if not cleaned:
            continue
        try:
            ids.append(int(cleaned))
        except ValueError:
            continue
    return tuple(dict.fromkeys(ids))


def _parse_admin_usernames(raw: str) -> tuple[str, ...]:
    names: list[str] = []
    for chunk in raw.split(","):
        cleaned = chunk.strip().lstrip("@").lower()
        if cleaned:
            names.append(cleaned)
    return tuple(dict.fromkeys(names))


@dataclass(frozen=True)
class BotConfig:
    """Immutable application settings loaded from environment variables."""

    bot_token: str
    admin_ids: tuple[int, ...]
    admin_usernames: tuple[str, ...]
    bot_name: str
    developer_username: str
    support_contact: str
    database_path: Path
    temp_dir: Path
    log_level: str
    max_file_size_mb: int
    telegram_local_api_url: str
    rate_limit_seconds: int
    max_concurrent_downloads: int
    max_active_per_user: int
    download_timeout_seconds: int
    temp_cleanup_max_age_minutes: int
    ffmpeg_path: str | None
    ytdlp_cookies_file: Path | None
    base_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent)

    @property
    def max_file_size_bytes(self) -> int:
        # Leave ~1 MB headroom for multipart form framing
        return max(1, (self.max_file_size_mb * 1024 * 1024) - (512 * 1024))

    def is_admin(self, user_id: int, username: str | None = None) -> bool:
        if user_id not in self.admin_ids:
            return False
        if self.admin_usernames:
            clean_username = (username or "").lstrip("@").lower()
            if clean_username not in self.admin_usernames:
                return False
        return True

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def validate(self) -> None:
        if not self.bot_token or self.bot_token == "YOUR_TELEGRAM_BOT_TOKEN_HERE":
            raise RuntimeError(
                "BOT_TOKEN is missing or still set to the placeholder value. "
                "Create a .env file from .env.example and set your Telegram Bot Token from @BotFather."
            )
        if not self.ffmpeg_path:
            raise RuntimeError(
                "FFmpeg binary not found. Please install ffmpeg (e.g. `sudo apt install ffmpeg`) "
                "or set FFMPEG_PATH in your .env file."
            )


def load_config(*, require_token: bool = True) -> BotConfig:
    """Load and return validated BotConfig from environment variables."""
    base_dir = Path(__file__).resolve().parent
    db_raw = os.getenv("DATABASE_PATH", "data/bot.db").strip() or "data/bot.db"
    temp_raw = os.getenv("TEMP_DIR", "temp_downloads").strip() or "temp_downloads"

    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = base_dir / db_path

    temp_path = Path(temp_raw)
    if not temp_path.is_absolute():
        temp_path = base_dir / temp_path

    ffmpeg_env = os.getenv("FFMPEG_PATH", "").strip()
    ffmpeg_resolved = ffmpeg_env if ffmpeg_env else shutil.which("ffmpeg")

    cookies_env = os.getenv("YTDLP_COOKIES_FILE", "").strip()
    cookies_path: Path | None = None
    if cookies_env:
        candidate = Path(cookies_env)
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        if candidate.exists():
            cookies_path = candidate

    cfg = BotConfig(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        admin_ids=_parse_admin_ids(os.getenv("ADMIN_IDS", "")),
        admin_usernames=_parse_admin_usernames(os.getenv("ADMIN_USERNAMES", "")),
        bot_name=os.getenv("BOT_NAME", "SAHIL OFFICIAL DOWNLOADER").strip() or "SAHIL OFFICIAL DOWNLOADER",
        developer_username=os.getenv("DEVELOPER_USERNAME", "@sahilmairvi").strip() or "@sahilmairvi",
        support_contact=os.getenv("SUPPORT_CONTACT", "@sahilmairvi").strip() or "@sahilmairvi",
        database_path=db_path,
        temp_dir=temp_path,
        log_level=(os.getenv("LOG_LEVEL", "INFO").strip() or "INFO").upper(),
        max_file_size_mb=_parse_int("MAX_FILE_SIZE_MB", 50, minimum=10),
        telegram_local_api_url=os.getenv("TELEGRAM_LOCAL_API_URL", "").strip(),
        rate_limit_seconds=_parse_int("RATE_LIMIT_SECONDS", 10, minimum=0),
        max_concurrent_downloads=_parse_int("MAX_CONCURRENT_DOWNLOADS", 3, minimum=1),
        max_active_per_user=_parse_int("MAX_ACTIVE_PER_USER", 1, minimum=1),
        download_timeout_seconds=_parse_int("DOWNLOAD_TIMEOUT_SECONDS", 300, minimum=30),
        temp_cleanup_max_age_minutes=_parse_int("TEMP_CLEANUP_MAX_AGE_MINUTES", 30, minimum=5),
        ffmpeg_path=ffmpeg_resolved,
        ytdlp_cookies_file=cookies_path,
        base_dir=base_dir,
    )
    cfg.ensure_directories()
    if require_token:
        cfg.validate()
    return cfg
