"""Asynchronous media extraction and download service powered by yt-dlp and FFmpeg."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Awaitable

import yt_dlp

from config import BotConfig
from utils.cleanup import cleanup_job_directory
from utils.validators import DetectedMediaURL, Platform

logger = logging.getLogger(__name__)

STANDARD_HEIGHTS = (360, 480, 720, 1080)


class DownloadError(Exception):
    """Base error for media extraction or downloading failures."""


class MetadataExtractionError(DownloadError):
    """Raised when video metadata cannot be retrieved."""


class MediaUnavailableError(DownloadError):
    """Raised when a video is private, deleted, geo-blocked, or age-restricted."""


class FileTooLargeError(DownloadError):
    """Raised when the downloaded media exceeds Telegram Bot API upload limits."""

    def __init__(self, size_bytes: int, limit_bytes: int, message: str | None = None) -> None:
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes
        super().__init__(message or "File exceeds Telegram upload size limit.")


class DownloadCancelledError(DownloadError):
    """Raised when a download is cancelled by the user."""


class DownloadTimeoutError(DownloadError):
    """Raised when a download exceeds the configured timeout."""


@dataclass(frozen=True)
class QualityOption:
    key: str
    label: str
    estimated_bytes: int | None
    is_audio: bool
    height: int | None = None


@dataclass(frozen=True)
class MediaInfo:
    url: str
    platform: Platform
    is_short: bool
    title: str
    uploader: str
    duration: int | None
    thumbnail_url: str | None
    options: tuple[QualityOption, ...]


@dataclass(frozen=True)
class DownloadProgress:
    stage: str  # "downloading" | "processing"
    percent: float
    downloaded_bytes: int
    total_bytes: int
    speed_bytes: float
    eta_seconds: int | None


@dataclass(frozen=True)
class DownloadedFile:
    file_path: Path
    thumbnail_path: Path | None
    job_dir: Path
    title: str
    uploader: str
    duration: int | None
    width: int | None
    height: int | None
    file_size: int
    is_audio: bool
    quality_label: str
    platform: Platform
    content_type: str


ProgressCallback = Callable[[DownloadProgress], Awaitable[None]]


def _estimate_format_size(fmt: dict[str, Any], duration: float | None) -> int | None:
    filesize = fmt.get("filesize") or fmt.get("filesize_approx")
    if isinstance(filesize, (int, float)) and filesize > 0:
        return int(filesize)
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if isinstance(tbr, (int, float)) and tbr > 0 and duration and duration > 0:
        return int((tbr * 1000.0 / 8.0) * duration)
    return None


def _pick_best_audio_size(formats: list[dict[str, Any]], duration: float | None) -> int:
    audio_formats = [
        f
        for f in formats
        if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    if not audio_formats:
        return int((128 * 1000 / 8) * duration) if duration else 0
    best = max(audio_formats, key=lambda f: float(f.get("abr") or f.get("tbr") or 0))
    return _estimate_format_size(best, duration) or 0


def _classify_yt_dlp_error(exc: Exception) -> DownloadError:
    msg = str(exc).lower()
    if "not a bot" in msg or "confirm you" in msg or "cookies" in msg:
        return MediaUnavailableError(
            "YouTube requested bot verification from this server IP. "
            "Add a Netscape YTDLP_COOKIES_FILE in .env or run on a clean VPS IP."
        )
    if any(
        token in msg
        for token in (
            "private",
            "unavailable",
            "removed",
            "age",
            "sign in",
            "login",
            "copyright",
            "blocked",
            "not available",
            "404",
        )
    ):
        return MediaUnavailableError(
            "This video is private, deleted, age-restricted, or unavailable in this region."
        )
    return MetadataExtractionError(
        "Unable to fetch media information. Please verify the link is public and try again."
    )


class MediaDownloader:
    """Thread-backed async yt-dlp & FFmpeg wrapper."""

    def __init__(self, config: BotConfig) -> None:
        self._config = config

    def _base_ydl_opts(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "nocheckcertificate": False,
            "socket_timeout": 25,
            "retries": 3,
            "fragment_retries": 3,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android_vr", "ios", "web"],
                }
            },
            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                )
            },
        }
        if self._config.ffmpeg_path:
            opts["ffmpeg_location"] = self._config.ffmpeg_path
        if self._config.ytdlp_cookies_file:
            opts["cookiefile"] = str(self._config.ytdlp_cookies_file)
        return opts

    async def fetch_media_info(self, detected: DetectedMediaURL) -> MediaInfo:
        """Extract metadata and available quality choices without downloading media."""
        return await asyncio.to_thread(self._extract_info_sync, detected)

    def _extract_info_sync(self, detected: DetectedMediaURL) -> MediaInfo:
        opts = self._base_ydl_opts()
        opts["skip_download"] = True

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(detected.url, download=False)
        except Exception as exc:
            logger.warning("Metadata extraction failed for %s: %s", detected.url, exc)
            raise _classify_yt_dlp_error(exc) from exc

        if not info:
            raise MetadataExtractionError("No media metadata returned for this URL.")

        if info.get("is_live"):
            raise MediaUnavailableError("Live streams cannot be downloaded while broadcasting.")

        title = str(info.get("title") or "Untitled Video").strip()
        uploader = str(info.get("uploader") or info.get("creator") or "Unknown Creator").strip()
        raw_duration = info.get("duration")
        duration = int(round(raw_duration)) if isinstance(raw_duration, (int, float)) else None
        thumbnail_url = info.get("thumbnail")
        formats: list[dict[str, Any]] = list(info.get("formats") or [])

        if detected.platform == Platform.TIKTOK:
            options = self._build_tiktok_options(formats, duration)
        else:
            options = self._build_youtube_options(formats, duration)

        return MediaInfo(
            url=detected.url,
            platform=detected.platform,
            is_short=detected.is_short,
            title=title,
            uploader=uploader,
            duration=duration,
            thumbnail_url=str(thumbnail_url) if thumbnail_url else None,
            options=tuple(options),
        )

    def _build_tiktok_options(
        self, formats: list[dict[str, Any]], duration: int | None
    ) -> list[QualityOption]:
        nowm_candidates = [
            f
            for f in formats
            if f.get("vcodec") not in (None, "none")
            and "watermark" not in str(f.get("format_id", "")).lower()
            and "watermark" not in str(f.get("format_note", "")).lower()
        ]
        wm_candidates = [
            f
            for f in formats
            if f.get("vcodec") not in (None, "none")
            and (
                "watermark" in str(f.get("format_id", "")).lower()
                or "watermark" in str(f.get("format_note", "")).lower()
                or "download_addr" in str(f.get("format_id", "")).lower()
            )
        ]

        nowm_best = (
            max(nowm_candidates, key=lambda f: (int(f.get("height") or 0), float(f.get("tbr") or 0)))
            if nowm_candidates
            else None
        )
        wm_best = (
            max(wm_candidates, key=lambda f: (int(f.get("height") or 0), float(f.get("tbr") or 0)))
            if wm_candidates
            else None
        )

        nowm_size = _estimate_format_size(nowm_best, duration) if nowm_best else None
        wm_size = _estimate_format_size(wm_best, duration) if wm_best else nowm_size
        mp3_size = int((192 * 1000 / 8) * duration) if duration else None

        return [
            QualityOption(
                key="tt_nowm",
                label="No Watermark (HD)",
                estimated_bytes=nowm_size,
                is_audio=False,
                height=int(nowm_best.get("height")) if nowm_best and nowm_best.get("height") else None,
            ),
            QualityOption(
                key="tt_wm",
                label="With Watermark",
                estimated_bytes=wm_size,
                is_audio=False,
                height=int(wm_best.get("height")) if wm_best and wm_best.get("height") else None,
            ),
            QualityOption(
                key="mp3",
                label="Audio MP3 (192kbps)",
                estimated_bytes=mp3_size,
                is_audio=True,
            ),
        ]

    def _build_youtube_options(
        self, formats: list[dict[str, Any]], duration: int | None
    ) -> list[QualityOption]:
        video_formats = [f for f in formats if f.get("vcodec") not in (None, "none")]
        available_heights = sorted(
            {int(f["height"]) for f in video_formats if isinstance(f.get("height"), (int, float))}
        )
        audio_size = _pick_best_audio_size(formats, duration)

        options: list[QualityOption] = []
        for target_h in STANDARD_HEIGHTS:
            matching = [
                f
                for f in video_formats
                if isinstance(f.get("height"), (int, float)) and int(f["height"]) == target_h
            ]
            # Also include if higher or exact format exists within reasonable tolerance
            if not matching and available_heights:
                # Only offer standard resolutions up to max available height (plus 360p fallback)
                max_h = max(available_heights)
                if target_h <= max_h and any(abs(h - target_h) <= 60 for h in available_heights):
                    matching = [
                        f
                        for f in video_formats
                        if isinstance(f.get("height"), (int, float))
                        and abs(int(f["height"]) - target_h) <= 60
                    ]
            if matching:
                best_fmt = max(
                    matching,
                    key=lambda f: (
                        1 if f.get("ext") == "mp4" else 0,
                        float(f.get("tbr") or 0),
                    ),
                )
                v_size = _estimate_format_size(best_fmt, duration)
                has_audio = best_fmt.get("acodec") not in (None, "none")
                est_total = (v_size + (0 if has_audio else audio_size)) if v_size else None
                options.append(
                    QualityOption(
                        key=f"{target_h}p",
                        label=f"{target_h}p MP4",
                        estimated_bytes=est_total,
                        is_audio=False,
                        height=target_h,
                    )
                )

        if not options and video_formats:
            best_any = max(
                video_formats,
                key=lambda f: (int(f.get("height") or 0), float(f.get("tbr") or 0)),
            )
            h_val = int(best_any.get("height") or 720)
            v_size = _estimate_format_size(best_any, duration)
            has_audio = best_any.get("acodec") not in (None, "none")
            options.append(
                QualityOption(
                    key="best",
                    label=f"{h_val}p MP4",
                    estimated_bytes=(v_size + (0 if has_audio else audio_size)) if v_size else None,
                    is_audio=False,
                    height=h_val,
                )
            )

        mp3_size = int((192 * 1000 / 8) * duration) if duration else None
        options.append(
            QualityOption(
                key="mp3",
                label="Audio MP3 (192kbps)",
                estimated_bytes=mp3_size,
                is_audio=True,
            )
        )
        return options

    async def download_media(
        self,
        *,
        user_id: int,
        media_info: MediaInfo,
        quality_key: str,
        cancel_event: threading.Event,
        on_progress: ProgressCallback | None = None,
    ) -> DownloadedFile:
        """Download and process selected media option in an isolated temp folder."""
        loop = asyncio.get_running_loop()
        job_dir = self._config.temp_dir / f"u{user_id}_{uuid.uuid4().hex[:10]}"
        job_dir.mkdir(parents=True, exist_ok=True)

        def emit_progress(progress: DownloadProgress) -> None:
            if on_progress is None or cancel_event.is_set():
                return
            asyncio.run_coroutine_threadsafe(on_progress(progress), loop)

        try:
            coro = asyncio.to_thread(
                self._download_sync,
                job_dir,
                media_info,
                quality_key,
                cancel_event,
                emit_progress,
            )
            return await asyncio.wait_for(coro, timeout=self._config.download_timeout_seconds)
        except asyncio.TimeoutError as exc:
            cancel_event.set()
            cleanup_job_directory(job_dir)
            raise DownloadTimeoutError(
                "Download timed out because the source was too slow. Please try a lower quality."
            ) from exc
        except asyncio.CancelledError as exc:
            cancel_event.set()
            cleanup_job_directory(job_dir)
            raise DownloadCancelledError("Download cancelled by user.") from exc
        except Exception:
            cleanup_job_directory(job_dir)
            raise

    def _download_sync(
        self,
        job_dir: Path,
        media_info: MediaInfo,
        quality_key: str,
        cancel_event: threading.Event,
        emit_progress: Callable[[DownloadProgress], None],
    ) -> DownloadedFile:
        is_audio = quality_key == "mp3"
        selected_option = next(
            (opt for opt in media_info.options if opt.key == quality_key),
            None,
        )
        quality_label = selected_option.label if selected_option else quality_key.upper()

        last_percent = -1.0
        processing_emitted = False

        def progress_hook(data: dict[str, Any]) -> None:
            nonlocal last_percent, processing_emitted
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            status = data.get("status")
            if status == "downloading":
                total = int(data.get("total_bytes") or data.get("total_bytes_estimate") or 0)
                downloaded = int(data.get("downloaded_bytes") or 0)
                speed = float(data.get("speed") or 0.0)
                eta = data.get("eta")
                percent = (downloaded / total * 100.0) if total > 0 else 0.0

                if total > self._config.max_file_size_bytes * 1.35:
                    # Abort early if the raw stream is clearly way above Telegram limits
                    raise FileTooLargeError(
                        total,
                        self._config.max_file_size_bytes,
                        (
                            f"Selected quality is too large for Telegram "
                            f"(estimated {total / (1024 * 1024):.1f} MB, limit {self._config.max_file_size_mb} MB). "
                            "Please choose a lower resolution or MP3 audio."
                        ),
                    )

                if last_percent < 0 or (percent - last_percent) >= 8.0 or percent >= 99.0:
                    last_percent = percent
                    emit_progress(
                        DownloadProgress(
                            stage="downloading",
                            percent=percent,
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            speed_bytes=speed,
                            eta_seconds=int(eta) if isinstance(eta, (int, float)) else None,
                        )
                    )
            elif status == "finished" and not processing_emitted:
                processing_emitted = True
                emit_progress(
                    DownloadProgress(
                        stage="processing",
                        percent=100.0,
                        downloaded_bytes=int(data.get("downloaded_bytes") or 0),
                        total_bytes=int(data.get("total_bytes") or data.get("downloaded_bytes") or 0),
                        speed_bytes=0.0,
                        eta_seconds=0,
                    )
                )

        def postprocessor_hook(data: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

        opts = self._base_ydl_opts()
        opts["outtmpl"] = str(job_dir / "%(id)s.%(ext)s")
        opts["progress_hooks"] = [progress_hook]
        opts["postprocessor_hooks"] = [postprocessor_hook]
        opts["writethumbnail"] = True

        if is_audio:
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                },
                {"key": "FFmpegMetadata", "add_metadata": True},
                {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
            ]
        else:
            opts["format"] = self._resolve_video_format_spec(media_info.platform, quality_key)
            opts["merge_output_format"] = "mp4"
            opts["postprocessors"] = [
                {"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"},
                {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
            ]

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(media_info.url, download=True)
        except DownloadCancelledError:
            raise
        except FileTooLargeError:
            raise
        except yt_dlp.utils.DownloadError as exc:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.") from exc
            if "FileTooLargeError" in str(exc):
                raise FileTooLargeError(0, self._config.max_file_size_bytes) from exc
            raise _classify_yt_dlp_error(exc) from exc
        except Exception as exc:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.") from exc
            logger.exception("Unexpected yt-dlp failure for %s", media_info.url)
            raise DownloadError("Download failed during media processing. Please try again.") from exc

        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")

        media_file, thumb_file = self._locate_output_files(job_dir, is_audio=is_audio)
        if media_file is None or not media_file.exists():
            raise DownloadError("Processed media file could not be located.")

        # Ensure Telegram-friendly H.264/AAC MP4 if a TikTok/YouTube stream used an exotic codec
        if not is_audio and media_file.suffix.lower() != ".mp4":
            converted = self._remux_or_transcode_mp4(media_file)
            if converted and converted.exists():
                media_file = converted

        file_size = media_file.stat().st_size
        if file_size > self._config.max_file_size_bytes:
            raise FileTooLargeError(
                file_size,
                self._config.max_file_size_bytes,
                (
                    f"Downloaded file is {file_size / (1024 * 1024):.1f} MB, which exceeds "
                    f"Telegram's {self._config.max_file_size_mb} MB upload limit. "
                    "Please choose a smaller resolution (e.g. 480p or 360p) or MP3 audio."
                ),
            )

        width = info.get("width") if isinstance(info, dict) else None
        height = info.get("height") if isinstance(info, dict) else None
        duration = info.get("duration") if isinstance(info, dict) else media_info.duration

        if media_info.platform == Platform.TIKTOK:
            content_type = "audio" if is_audio else "video"
        elif is_audio:
            content_type = "audio"
        elif media_info.is_short:
            content_type = "shorts"
        else:
            content_type = "video"

        return DownloadedFile(
            file_path=media_file,
            thumbnail_path=thumb_file,
            job_dir=job_dir,
            title=media_info.title,
            uploader=media_info.uploader,
            duration=int(round(duration)) if isinstance(duration, (int, float)) else media_info.duration,
            width=int(width) if isinstance(width, (int, float)) else None,
            height=int(height) if isinstance(height, (int, float)) else None,
            file_size=file_size,
            is_audio=is_audio,
            quality_label=quality_label,
            platform=media_info.platform,
            content_type=content_type,
        )

    def _resolve_video_format_spec(self, platform: Platform, quality_key: str) -> str:
        if platform == Platform.TIKTOK:
            if quality_key == "tt_wm":
                return (
                    "best[format_note*=watermark]/best[format_id*=watermark]/"
                    "best[format_id=download]/best[format_id*=download_addr]/best"
                )
            return (
                "best[format_id!*=watermark][format_note!*=watermark][format_id!=download][vcodec^=h264][ext=mp4]/"
                "best[format_id!*=watermark][format_note!*=watermark][format_id!=download][vcodec^=avc1][ext=mp4]/"
                "bestvideo[format_id!*=watermark][format_note!*=watermark][ext=mp4]+bestaudio[ext=m4a]/"
                "best[format_id!*=watermark][format_note!*=watermark][ext=mp4]/"
                "best[format_id!*=watermark][format_note!*=watermark]/best"
            )

        if quality_key.endswith("p") and quality_key[:-1].isdigit():
            h = int(quality_key[:-1])
            return (
                f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}]+bestaudio/"
                f"best[height<={h}][ext=mp4]/best[height<={h}]/best"
            )

        return (
            "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        )

    def _locate_output_files(
        self, job_dir: Path, *, is_audio: bool
    ) -> tuple[Path | None, Path | None]:
        thumb_file: Path | None = None
        media_candidates: list[Path] = []

        image_exts = {".jpg", ".jpeg", ".png", ".webp"}
        preferred_exts = {".mp3", ".m4a"} if is_audio else {".mp4", ".mkv", ".webm", ".mov"}

        for path in job_dir.iterdir():
            if not path.is_file():
                continue
            ext = path.suffix.lower()
            if ext in image_exts:
                if thumb_file is None or ext == ".jpg":
                    thumb_file = path
            elif ext in preferred_exts and not path.name.endswith(".part"):
                media_candidates.append(path)

        if not media_candidates:
            # Fallback to largest non-image file
            other_files = [
                p for p in job_dir.iterdir()
                if p.is_file() and p.suffix.lower() not in image_exts and not p.name.endswith(".part")
            ]
            if other_files:
                media_candidates = other_files

        if not media_candidates:
            return None, thumb_file

        media_file = max(media_candidates, key=lambda p: p.stat().st_size)
        return media_file, thumb_file

    def _remux_or_transcode_mp4(self, source: Path) -> Path | None:
        if not self._config.ffmpeg_path:
            return None
        target = source.with_suffix(".mp4")
        if target == source:
            return source
        cmd = [
            self._config.ffmpeg_path,
            "-y",
            "-i",
            str(source),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(target),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and target.exists():
            source.unlink(missing_ok=True)
            return target
        return source
