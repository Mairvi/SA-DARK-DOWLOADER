"""Automated workflow tests for SA DARK DOWNLOADER.

Tests URL validation, rate limiting, queue concurrency & cancellation,
temporary file cleanup, FFmpeg remuxing, and downloader option building.
Uses lightweight stubs for external packages (`dotenv`, `yt_dlp`) when running
in an isolated environment without third-party pip packages installed.
"""

from __future__ import annotations

import asyncio
import importlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _install_test_stubs_if_missing() -> None:
    """Provide minimal module stubs only if third-party packages are absent."""
    if "dotenv" not in sys.modules:
        try:
            importlib.import_module("dotenv")
        except ImportError:
            dotenv_mod = types.ModuleType("dotenv")
            dotenv_mod.load_dotenv = lambda *a, **kw: False
            sys.modules["dotenv"] = dotenv_mod

    if "yt_dlp" not in sys.modules:
        try:
            importlib.import_module("yt_dlp")
        except ImportError:
            yt_dlp_mod = types.ModuleType("yt_dlp")
            yt_dlp_utils = types.ModuleType("yt_dlp.utils")

            class FakeDownloadError(Exception):
                pass

            class FakeYoutubeDL:
                def __init__(self, opts):
                    self.opts = opts

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

                def extract_info(self, url, download=False):
                    return {}

            yt_dlp_utils.DownloadError = FakeDownloadError
            yt_dlp_mod.utils = yt_dlp_utils
            yt_dlp_mod.YoutubeDL = FakeYoutubeDL
            sys.modules["yt_dlp"] = yt_dlp_mod
            sys.modules["yt_dlp.utils"] = yt_dlp_utils


_install_test_stubs_if_missing()

from config import load_config
from utils.cleanup import cleanup_job_directory, cleanup_stale_temp_dirs
from utils.formatters import escape_html, format_bytes, format_duration, render_progress_bar
from utils.rate_limiter import RateLimiter
from utils.validators import Platform, detect_supported_url
from services.downloader import (
    DownloadCancelledError,
    FileTooLargeError,
    MediaDownloader,
    MediaInfo,
)
from services.queue_manager import QueueFullError, QueueManager


class TestValidatorsAndFormatters(unittest.TestCase):
    def test_detects_tiktok_urls(self) -> None:
        cases = [
            "https://www.tiktok.com/@creator/video/7123456789012345678",
            "https://vm.tiktok.com/ZM8abc123/",
            "Check this out https://vt.tiktok.com/ZSNxyz999/!",
        ]
        for text in cases:
            res = detect_supported_url(text)
            self.assertIsNotNone(res, f"Expected TikTok match for: {text}")
            assert res is not None
            self.assertEqual(res.platform, Platform.TIKTOK)
            self.assertFalse(res.is_short)

    def test_detects_youtube_and_shorts(self) -> None:
        yt = detect_supported_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIsNotNone(yt)
        assert yt is not None
        self.assertEqual(yt.platform, Platform.YOUTUBE)
        self.assertFalse(yt.is_short)

        short = detect_supported_url("https://youtube.com/shorts/abc123XYZ?feature=share")
        self.assertIsNotNone(short)
        assert short is not None
        self.assertEqual(short.platform, Platform.YOUTUBE)
        self.assertTrue(short.is_short)

        youtu_be = detect_supported_url("https://youtu.be/dQw4w9WgXcQ")
        self.assertIsNotNone(youtu_be)
        assert youtu_be is not None
        self.assertEqual(youtu_be.platform, Platform.YOUTUBE)

    def test_rejects_invalid_and_ssrf_urls(self) -> None:
        rejected = [
            "hello world",
            "ftp://youtube.com/watch?v=123",
            "http://127.0.0.1/watch?v=123",
            "http://localhost:8080/video",
            "https://192.168.1.10/tiktok",
            "https://vimeo.com/123456",
            "https://www.tiktok.com/",
        ]
        for text in rejected:
            self.assertIsNone(detect_supported_url(text), f"Should reject: {text}")

    def test_formatters(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024 * 1024 * 12.5), "12.5 MB")
        self.assertEqual(format_duration(65), "01:05")
        self.assertEqual(format_duration(3661), "01:01:01")
        self.assertEqual(escape_html("<script>&\"</script>"), "&lt;script&gt;&amp;&quot;&lt;/script&gt;")
        self.assertIn("50%", render_progress_bar(50))


class TestRateLimiterAndQueue(unittest.IsolatedAsyncioTestCase):
    async def test_rate_limiter_cooldown_and_bypass(self) -> None:
        limiter = RateLimiter(cooldown_seconds=5)
        self.assertEqual(await limiter.check_and_consume(1001), 0.0)
        wait = await limiter.check_and_consume(1001)
        self.assertGreater(wait, 0.0)
        self.assertEqual(await limiter.check_and_consume(1001, bypass=True), 0.0)

    async def test_queue_selection_and_cancel(self) -> None:
        qm = QueueManager(max_concurrent_downloads=2, max_active_per_user=1)
        info = MediaInfo(
            url="https://youtu.be/test123",
            platform=Platform.YOUTUBE,
            is_short=False,
            title="Test Video",
            uploader="Test Channel",
            duration=45,
            thumbnail_url=None,
            options=(),
        )
        token = await qm.store_selection(42, info)
        self.assertIsNotNone(await qm.get_selection(token, 42))
        self.assertIsNone(await qm.get_selection(token, 999))

        job = await qm.register_job(42, info.url, "720p")
        with self.assertRaises(QueueFullError):
            await qm.register_job(42, info.url, "480p")

        cancelled = await qm.cancel_user_jobs(42)
        self.assertEqual(cancelled, 1)
        self.assertTrue(job.cancel_event.is_set())
        await qm.unregister_job(job)
        self.assertFalse(await qm.has_active_job(42))


class TestDownloaderAndFFmpegWorkflow(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="sahil_test_"))
        self.config = load_config(require_token=False)
        # Override temp_dir safely via object.__setattr__ since BotConfig is frozen
        object.__setattr__(self.config, "temp_dir", self.tmp_dir)
        object.__setattr__(self.config, "max_file_size_mb", 50)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    async def test_metadata_builds_youtube_and_tiktok_options(self) -> None:
        downloader = MediaDownloader(self.config)

        yt_info_payload = {
            "title": "Sample YouTube Video",
            "uploader": "Sahil Channel",
            "duration": 120,
            "thumbnail": "https://i.ytimg.com/vi/test/hqdefault.jpg",
            "formats": [
                {"vcodec": "avc1", "acodec": "none", "height": 360, "ext": "mp4", "filesize": 4_000_000},
                {"vcodec": "avc1", "acodec": "none", "height": 480, "ext": "mp4", "filesize": 7_000_000},
                {"vcodec": "avc1", "acodec": "none", "height": 720, "ext": "mp4", "filesize": 14_000_000},
                {"vcodec": "avc1", "acodec": "none", "height": 1080, "ext": "mp4", "filesize": 28_000_000},
                {"vcodec": "none", "acodec": "mp4a", "abr": 128, "filesize": 1_900_000},
            ],
        }

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=False):
                return yt_info_payload

        detected_yt = detect_supported_url("https://youtu.be/dQw4w9WgXcQ")
        assert detected_yt is not None
        with mock.patch("services.downloader.yt_dlp.YoutubeDL", FakeYDL):
            info = await downloader.fetch_media_info(detected_yt)

        keys = [opt.key for opt in info.options]
        self.assertEqual(keys, ["360p", "480p", "720p", "1080p", "mp3"])

        tt_payload = {
            "title": "Sample TikTok",
            "uploader": "TikTok Creator",
            "duration": 18,
            "formats": [
                {"format_id": "h264_540p", "vcodec": "h264", "acodec": "aac", "height": 960, "filesize": 3_200_000},
                {"format_id": "download_addr-0", "format_note": "watermark", "vcodec": "h264", "acodec": "aac", "height": 960, "filesize": 3_500_000},
            ],
        }

        class FakeTikTokYDL(FakeYDL):
            def extract_info(self, url, download=False):
                return tt_payload

        detected_tt = detect_supported_url("https://www.tiktok.com/@creator/video/123456789")
        assert detected_tt is not None
        with mock.patch("services.downloader.yt_dlp.YoutubeDL", FakeTikTokYDL):
            tt_info = await downloader.fetch_media_info(detected_tt)

        self.assertEqual([o.key for o in tt_info.options], ["tt_nowm", "tt_wm", "mp3"])

    async def test_download_workflow_ffmpeg_and_cleanup(self) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("FFmpeg not installed in environment")

        downloader = MediaDownloader(self.config)
        detected = detect_supported_url("https://youtu.be/test123")
        assert detected is not None

        media_info = MediaInfo(
            url=detected.url,
            platform=Platform.YOUTUBE,
            is_short=False,
            title="FFmpeg Integration Clip",
            uploader="Test Suite",
            duration=2,
            thumbnail_url=None,
            options=tuple(downloader._build_youtube_options([{"vcodec": "avc1", "acodec": "mp4a", "height": 360, "ext": "mp4", "filesize": 100000}], 2)),
        )

        progress_events = []

        async def on_progress(p):
            progress_events.append(p)

        class FakeDownloadYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=False):
                out_dir = Path(self.opts["outtmpl"]).parent
                mkv_path = out_dir / "sample123.mkv"
                # Generate a real 1-second video + silent audio with FFmpeg
                subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=c=blue:s=320x240:d=1",
                        "-f",
                        "lavfi",
                        "-i",
                        "anullsrc=r=44100:cl=stereo",
                        "-t",
                        "1",
                        "-c:v",
                        "mpeg4",
                        "-c:a",
                        "aac",
                        str(mkv_path),
                    ],
                    check=True,
                    capture_output=True,
                )
                for hook in self.opts.get("progress_hooks", []):
                    hook({"status": "downloading", "downloaded_bytes": 500, "total_bytes": 1000, "speed": 250000, "eta": 1})
                    hook({"status": "finished", "downloaded_bytes": 1000, "total_bytes": 1000})
                return {"width": 320, "height": 240, "duration": 1}

        cancel_event = threading.Event()
        with mock.patch("services.downloader.yt_dlp.YoutubeDL", FakeDownloadYDL):
            result = await downloader.download_media(
                user_id=777,
                media_info=media_info,
                quality_key="360p",
                cancel_event=cancel_event,
                on_progress=on_progress,
            )

        self.assertTrue(result.file_path.exists())
        self.assertEqual(result.file_path.suffix, ".mp4")
        self.assertGreater(result.file_size, 0)
        self.assertGreaterEqual(len(progress_events), 1)

        # Verify automatic cleanup deletes the job directory completely
        cleanup_job_directory(result.job_dir)
        self.assertFalse(result.job_dir.exists())

    async def test_download_cancellation_and_size_limit_cleanup(self) -> None:
        downloader = MediaDownloader(self.config)
        media_info = MediaInfo(
            url="https://youtu.be/cancel123",
            platform=Platform.YOUTUBE,
            is_short=False,
            title="Cancel Test",
            uploader="Test",
            duration=10,
            thumbnail_url=None,
            options=(),
        )

        class CancelYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=False):
                for hook in self.opts.get("progress_hooks", []):
                    hook({"status": "downloading", "downloaded_bytes": 100, "total_bytes": 1000})
                return {}

        cancel_event = threading.Event()
        cancel_event.set()
        with mock.patch("services.downloader.yt_dlp.YoutubeDL", CancelYDL):
            with self.assertRaises(DownloadCancelledError):
                await downloader.download_media(
                    user_id=888,
                    media_info=media_info,
                    quality_key="360p",
                    cancel_event=cancel_event,
                )
        # Ensure zero leftover temp dirs
        self.assertEqual(list(self.tmp_dir.iterdir()), [])

        class OversizedYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=False):
                for hook in self.opts.get("progress_hooks", []):
                    hook({"status": "downloading", "downloaded_bytes": 1024, "total_bytes": 90 * 1024 * 1024})
                return {}

        fresh_cancel = threading.Event()
        with mock.patch("services.downloader.yt_dlp.YoutubeDL", OversizedYDL):
            with self.assertRaises(FileTooLargeError):
                await downloader.download_media(
                    user_id=889,
                    media_info=media_info,
                    quality_key="1080p",
                    cancel_event=fresh_cancel,
                )
        self.assertEqual(list(self.tmp_dir.iterdir()), [])


class TestSQLiteSchema(unittest.TestCase):
    def test_sqlite_schema_executes_cleanly(self) -> None:
        # Verify the SQLite DDL from database/db.py executes cleanly with stdlib sqlite3
        db_source = (PROJECT_ROOT / "database" / "db.py").read_text(encoding="utf-8")
        start = db_source.index("CREATE TABLE IF NOT EXISTS users")
        end = db_source.index('"""', start)
        ddl = db_source[start:end]
        conn = sqlite3.connect(":memory:")
        conn.executescript(ddl)
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        self.assertTrue({"users", "downloads", "settings", "required_groups"}.issubset(tables))
        conn.close()


class TestForceJoinAndSettings(unittest.IsolatedAsyncioTestCase):
    async def test_normalize_telegram_link_and_chat_id(self) -> None:
        from services.force_join import normalize_chat_id, normalize_telegram_link

        url, chat = normalize_telegram_link("@SahilOfficialGroup")
        self.assertEqual(url, "https://t.me/SahilOfficialGroup")
        self.assertEqual(chat, "@SahilOfficialGroup")

        url2, chat2 = normalize_telegram_link("https://t.me/sahil_updates")
        self.assertEqual(url2, "https://t.me/sahil_updates")
        self.assertEqual(chat2, "@sahil_updates")

        url3, chat3 = normalize_telegram_link("https://t.me/+AbCdEfGh123")
        self.assertEqual(url3, "https://t.me/+AbCdEfGh123")
        self.assertIsNone(chat3)

        self.assertEqual(normalize_telegram_link("https://evil.com/phish"), (None, None))
        self.assertEqual(normalize_chat_id("-1001234567890"), "-1001234567890")
        self.assertEqual(normalize_chat_id("@my_channel"), "@my_channel")
        self.assertIsNone(normalize_chat_id("skip"))

    async def test_groups_crud_settings_and_membership_gate(self) -> None:
        from database.db import Database
        from services.force_join import check_user_membership

        tmp = Path(tempfile.mkdtemp(prefix="sahil_fg_"))
        try:
            db = Database(tmp / "test.db")
            await db.connect()

            await db.set_setting("support_contact", "@new_support")
            await db.set_setting("bot_name", "SAHIL CUSTOM BOT")
            settings = await db.get_bot_settings()
            self.assertEqual(settings.support_contact, "@new_support")
            self.assertEqual(settings.bot_name, "SAHIL CUSTOM BOT")

            g1 = await db.add_required_group(
                title="Group One",
                invite_link="https://t.me/group_one",
                chat_id="@group_one",
            )
            g2 = await db.add_required_group(
                title="Group Two",
                invite_link="https://t.me/group_two",
                chat_id="@group_two",
            )
            updated = await db.update_required_group(g2.id, title="Group Two Updated")
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated.title, "Group Two Updated")

            class FakeMember:
                def __init__(self, status: str) -> None:
                    self.status = status
                    self.is_member = status in {"member", "administrator", "creator"}

            class FakeBot:
                def __init__(self, membership: dict[str, str]) -> None:
                    self.membership = membership

                async def get_chat_member(self, chat_id, user_id):
                    st = self.membership.get(str(chat_id), "left")
                    if st == "error":
                        raise RuntimeError("Chat not found")
                    return FakeMember(st)

            # Default required_group_count=0 => ALL (2 of 2) must be joined
            res_locked = await check_user_membership(
                FakeBot({"@group_one": "member", "@group_two": "left"}),
                db,
                12345,
            )
            self.assertFalse(res_locked.unlocked)
            self.assertEqual(res_locked.joined_count, 1)
            self.assertEqual(res_locked.required_count, 2)

            # Setting required_group_count=1 => joining 1 of 2 unlocks the bot
            await db.set_required_group_count(1)
            res_partial_ok = await check_user_membership(
                FakeBot({"@group_one": "member", "@group_two": "left"}),
                db,
                12345,
            )
            self.assertTrue(res_partial_ok.unlocked)
            self.assertEqual(res_partial_ok.required_count, 1)

            # Disabling gate unlocks everyone even with 0 joined
            await db.set_force_join_enabled(False)
            res_disabled = await check_user_membership(
                FakeBot({"@group_one": "left", "@group_two": "left"}),
                db,
                12345,
            )
            self.assertTrue(res_disabled.unlocked)

            self.assertTrue(await db.delete_required_group(g1.id))
            self.assertEqual(len(await db.list_required_groups()), 1)

            await db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    async def test_admin_id_only_and_sa_dark_branding(self) -> None:
        from database.db import DEFAULT_FORCE_JOIN_MESSAGE, DEFAULT_WELCOME_MESSAGE, Database
        from keyboards.inline import force_join_keyboard, required_count_keyboard
        from services.force_join import JoinCheckResult

        self.assertIn("SA DARK DOWNLOADER", DEFAULT_WELCOME_MESSAGE)
        self.assertIn("SA DARK DOWNLOADER", DEFAULT_FORCE_JOIN_MESSAGE)
        self.assertIn("Verify", DEFAULT_FORCE_JOIN_MESSAGE)

        cfg = load_config(require_token=False)
        object.__setattr__(cfg, "admin_ids", (7666927782,))
        object.__setattr__(cfg, "admin_usernames", ("someone_else",))
        # Strictly checks numeric Telegram user ID only
        self.assertTrue(cfg.is_admin(7666927782, "any_username"))
        self.assertTrue(cfg.is_admin(7666927782, None))
        self.assertFalse(cfg.is_admin(123456789, "sahilmairvi"))

        # Confirm only /admin is registered as a Command on admin_router
        admin_src = (PROJECT_ROOT / "handlers" / "admin.py").read_text(encoding="utf-8")
        self.assertIn('Command("admin")', admin_src)
        for old_cmd in ("groups", "settings", "maintenance", "ban", "unban", "broadcast"):
            self.assertNotIn(f'Command("{old_cmd}")', admin_src)

        # Confirm required_count_keyboard always exposes ALL, 1, 2, 3
        rk = required_count_keyboard(total_enabled=1, current_count=2)
        labels = [btn.text for row in rk.inline_keyboard for btn in row]
        self.assertTrue(any("ALL" in lbl for lbl in labels))
        self.assertTrue(any("1" in lbl for lbl in labels))
        self.assertTrue(any("2" in lbl for lbl in labels))
        self.assertTrue(any("3" in lbl for lbl in labels))

        # Confirm force_join_keyboard includes Verify button
        tmp = Path(tempfile.mkdtemp(prefix="sahil_kb_"))
        try:
            db = Database(tmp / "kb.db")
            await db.connect()
            settings = await db.get_bot_settings(cfg)
            await db.close()
            fjk = force_join_keyboard(
                JoinCheckResult(
                    unlocked=False,
                    required_count=1,
                    joined_count=0,
                    total_enabled=1,
                    statuses=(),
                    settings=settings,
                )
            )
            verify_labels = [btn.text for row in fjk.inline_keyboard for btn in row]
            self.assertTrue(any("Verify" in lbl for lbl in verify_labels))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
