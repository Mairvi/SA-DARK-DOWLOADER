"""Centralized configuration loader for SA DARK DOWNLOADER."""

from __future__ import annotations

import base64
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


def _clean_env(env_key: str, default: str = "") -> str:
    """Read an env var and strip whitespace plus accidental wrapping quotes."""
    raw = os.getenv(env_key)
    if raw is None:
        return default
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        cleaned = cleaned[1:-1].strip()
    return cleaned if cleaned else default


def _parse_int(env_key: str, default: int, minimum: int = 1) -> int:
    raw = _clean_env(env_key, "")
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
        cleaned = chunk.strip().strip('"').strip("'")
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
        cleaned = chunk.strip().strip('"').strip("'").lstrip("@").lower()
        if cleaned:
            names.append(cleaned)
    return tuple(dict.fromkeys(names))


def _resolve_cookies_file(base_dir: Path, temp_dir: Path) -> Path | None:
    """Resolve cookies from YTDLP_COOKIES_FILE or optional YTDLP_COOKIES_BASE64."""
    cookies_env = _clean_env("YTDLP_COOKIES_FILE", "")
    if cookies_env:
        candidate = Path(cookies_env)
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        if candidate.exists():
            return candidate
        logger.warning("YTDLP_COOKIES_FILE points to a missing file: %s", candidate)

    cookies_b64 = _clean_env("YTDLP_COOKIES_BASE64", "")
    if cookies_b64:
        try:
            decoded = base64.b64decode(cookies_b64, validate=True)
            temp_dir.mkdir(parents=True, exist_ok=True)
            out_path = temp_dir / ".ytdlp_cookies.txt"
            out_path.write_bytes(decoded)
            try:
                os.chmod(out_path, 0o600)
            except OSError:
                pass
            return out_path
        except Exception as exc:
            logger.warning("Failed to decode YTDLP_COOKIES_BASE64 (ignoring): %s", exc)

    return None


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
        # Leave ~512 KB headroom for multipart form framing
        return max(1, (self.max_file_size_mb * 1024 * 1024) - (512 * 1024))

    def is_admin(self, user_id: int, username: str | None = None) -> bool:
        """Authorize admin access strictly by configured numeric Telegram user IDs."""
        return user_id in self.admin_ids

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def validate(self, *, require_ffmpeg: bool = False) -> None:
        if not self.bot_token or self.bot_token == "YOUR_TELEGRAM_BOT_TOKEN_HERE":
            raise RuntimeError(
                "BOT_TOKEN is missing or still set to the placeholder value. "
                "Set BOT_TOKEN in your .env file or Railway Variables."
            )
        if not self.ffmpeg_path:
            msg = (
                "FFmpeg binary not found. Install ffmpeg (or deploy with the included Dockerfile) "
                "for full video remuxing and MP3 extraction."
            )
            if require_ffmpeg:
                raise RuntimeError(msg)
            logger.warning("%s", msg)


def load_config(*, require_token: bool = True, require_ffmpeg: bool = False) -> BotConfig:
    """Load and return validated BotConfig from environment variables."""
    base_dir = Path(__file__).resolve().parent
    volume_mount = _clean_env("RAILWAY_VOLUME_MOUNT_PATH", "")
    default_db_raw = str(Path(volume_mount) / "bot.db") if volume_mount else "data/bot.db"
    db_raw = _clean_env("DATABASE_PATH", default_db_raw)
    temp_raw = _clean_env("TEMP_DIR", "temp_downloads")

    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = base_dir / db_path

    temp_path = Path(temp_raw)
    if not temp_path.is_absolute():
        temp_path = base_dir / temp_path

    ffmpeg_env = _clean_env("FFMPEG_PATH", "")
    ffmpeg_resolved = ffmpeg_env if ffmpeg_env else shutil.which("ffmpeg")
    cookies_path = _resolve_cookies_file(base_dir, temp_path)

    cfg = BotConfig(
        bot_token=_clean_env("BOT_TOKEN", ""),
        admin_ids=_parse_admin_ids(_clean_env("ADMIN_IDS", "")),
        admin_usernames=_parse_admin_usernames(_clean_env("ADMIN_USERNAMES", "")),
        bot_name=_clean_env("BOT_NAME", "SA DARK DOWNLOADER"),
        developer_username=_clean_env("DEVELOPER_USERNAME", "@sahilmairvi"),
        support_contact=_clean_env("SUPPORT_CONTACT", "@sahilmairvi"),
        database_path=db_path,
        temp_dir=temp_path,
        log_level=_clean_env("LOG_LEVEL", "INFO").upper(),
        max_file_size_mb=_parse_int("MAX_FILE_SIZE_MB", 50, minimum=10),
        telegram_local_api_url=_clean_env("TELEGRAM_LOCAL_API_URL", ""),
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
        cfg.validate(require_ffmpeg=require_ffmpeg)
    return cfg
