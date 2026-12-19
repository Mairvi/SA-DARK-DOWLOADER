"""JSON CLI bridge allowing the web console backend to reuse the real Python downloader and SQLite DB."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import load_config
from database.db import Database
from services.downloader import DownloadError, MediaDownloader
from services.force_join import normalize_chat_id, normalize_telegram_link
from utils.validators import detect_supported_url

ALLOWED_SETTING_KEYS = {
    "bot_name",
    "support_contact",
    "developer_username",
    "welcome_message",
    "force_join_message",
    "force_join_enabled",
    "required_group_count",
    "maintenance_mode",
}


def _emit_json(payload: dict) -> None:
    sys.__stdout__.write("\n" + json.dumps(payload) + "\n")
    sys.__stdout__.flush()


async def cmd_inspect(url: str) -> int:
    detected = detect_supported_url(url)
    if detected is None:
        _emit_json({"ok": False, "error": "Unsupported or invalid URL. Only public TikTok and YouTube/Shorts links are allowed."})
        return 1

    config = load_config(require_token=False)
    downloader = MediaDownloader(config)
    try:
        info = await downloader.fetch_media_info(detected)
    except DownloadError as exc:
        _emit_json({"ok": False, "error": str(exc)})
        return 1

    _emit_json(
        {
            "ok": True,
            "data": {
                "url": info.url,
                "platform": info.platform.value,
                "is_short": info.is_short,
                "title": info.title,
                "uploader": info.uploader,
                "duration": info.duration,
                "thumbnail_url": info.thumbnail_url,
                "options": [asdict(opt) for opt in info.options],
            },
        }
    )
    return 0


async def cmd_download(url: str, quality_key: str) -> int:
    detected = detect_supported_url(url)
    if detected is None:
        _emit_json({"ok": False, "error": "Unsupported or invalid URL."})
        return 1

    config = load_config(require_token=False)
    downloader = MediaDownloader(config)
    try:
        info = await downloader.fetch_media_info(detected)
        downloaded = await downloader.download_media(
            user_id=0,
            media_info=info,
            quality_key=quality_key,
            cancel_event=threading.Event(),
        )
    except DownloadError as exc:
        _emit_json({"ok": False, "error": str(exc)})
        return 1

    db = Database(config.database_path)
    await db.connect()
    try:
        await db.upsert_user(user_id=0, username="web_console", full_name="Web Console")
        await db.log_download(
            user_id=0,
            platform=downloaded.platform.value,
            content_type=downloaded.content_type,
            quality=quality_key,
            title=downloaded.title,
            url=info.url,
            file_size_bytes=downloaded.file_size,
            status="success",
        )
    finally:
        await db.close()

    _emit_json(
        {
            "ok": True,
            "data": {
                "file_path": str(downloaded.file_path),
                "job_dir": str(downloaded.job_dir),
                "file_name": downloaded.file_path.name,
                "title": downloaded.title,
                "uploader": downloaded.uploader,
                "duration": downloaded.duration,
                "file_size": downloaded.file_size,
                "is_audio": downloaded.is_audio,
                "quality_label": downloaded.quality_label,
            },
        }
    )
    return 0


async def cmd_stats() -> int:
    config = load_config(require_token=False)
    db = Database(config.database_path)
    await db.connect()
    try:
        stats = await db.get_admin_stats()
        recent = await db.get_recent_downloads(limit=5)
    finally:
        await db.close()

    _emit_json(
        {
            "ok": True,
            "data": {
                "stats": asdict(stats),
                "recent": recent,
            },
        }
    )
    return 0


async def cmd_config_get() -> int:
    config = load_config(require_token=False)
    db = Database(config.database_path)
    await db.connect()
    try:
        settings = await db.get_bot_settings(config)
        groups = await db.list_required_groups(only_enabled=False)
    finally:
        await db.close()

    _emit_json(
        {
            "ok": True,
            "data": {
                "settings": asdict(settings),
                "groups": [asdict(g) for g in groups],
            },
        }
    )
    return 0


async def cmd_settings_save(payload_json: str) -> int:
    try:
        payload = json.loads(payload_json)
    except json.JSONDecodeError:
        _emit_json({"ok": False, "error": "Invalid JSON payload."})
        return 1

    if not isinstance(payload, dict):
        _emit_json({"ok": False, "error": "Payload must be an object."})
        return 1

    config = load_config(require_token=False)
    db = Database(config.database_path)
    await db.connect()
    try:
        for key, raw_val in payload.items():
            if key not in ALLOWED_SETTING_KEYS:
                continue
            if key in {"force_join_enabled", "maintenance_mode"}:
                await db.set_setting(key, "1" if bool(raw_val) else "0")
            elif key == "required_group_count":
                try:
                    count = max(0, int(raw_val))
                except (ValueError, TypeError):
                    count = 0
                await db.set_setting(key, str(count))
            else:
                text = str(raw_val or "").strip()
                if text:
                    max_len = 1500 if key in {"welcome_message", "force_join_message"} else 120
                    await db.set_setting(key, text[:max_len])
        settings = await db.get_bot_settings(config)
        groups = await db.list_required_groups(only_enabled=False)
    finally:
        await db.close()

    _emit_json(
        {
            "ok": True,
            "data": {
                "settings": asdict(settings),
                "groups": [asdict(g) for g in groups],
            },
        }
    )
    return 0


async def cmd_group_add(payload_json: str) -> int:
    try:
        payload = json.loads(payload_json)
    except json.JSONDecodeError:
        _emit_json({"ok": False, "error": "Invalid JSON payload."})
        return 1

    title = str(payload.get("title") or "").strip()
    raw_link = str(payload.get("invite_link") or "").strip()
    raw_chat = payload.get("chat_id")

    link, auto_chat = normalize_telegram_link(raw_link)
    if not link:
        _emit_json({"ok": False, "error": "Please enter a valid Telegram invite link (https://t.me/...) or @username."})
        return 1

    explicit_chat = normalize_chat_id(str(raw_chat)) if raw_chat not in (None, "") else None
    final_chat = explicit_chat or auto_chat
    enabled = bool(payload.get("enabled", True))

    config = load_config(require_token=False)
    db = Database(config.database_path)
    await db.connect()
    try:
        group = await db.add_required_group(
            title=title or "Required Group",
            invite_link=link,
            chat_id=final_chat,
            enabled=enabled,
        )
    finally:
        await db.close()

    _emit_json({"ok": True, "data": asdict(group)})
    return 0


async def cmd_group_update(group_id_raw: str, payload_json: str) -> int:
    if not group_id_raw.isdigit():
        _emit_json({"ok": False, "error": "Invalid group ID."})
        return 1
    group_id = int(group_id_raw)
    try:
        payload = json.loads(payload_json)
    except json.JSONDecodeError:
        _emit_json({"ok": False, "error": "Invalid JSON payload."})
        return 1

    kwargs: dict = {}
    if "title" in payload:
        t = str(payload["title"] or "").strip()
        if t:
            kwargs["title"] = t
    if "invite_link" in payload:
        link, auto_chat = normalize_telegram_link(str(payload["invite_link"] or ""))
        if not link:
            _emit_json({"ok": False, "error": "Invalid Telegram invite link."})
            return 1
        kwargs["invite_link"] = link
        if "chat_id" not in payload and auto_chat:
            kwargs["chat_id"] = auto_chat
    if "chat_id" in payload:
        raw_c = payload["chat_id"]
        if raw_c is None or str(raw_c).strip() == "":
            kwargs["chat_id"] = None
        else:
            norm_c = normalize_chat_id(str(raw_c))
            if norm_c is None:
                _emit_json({"ok": False, "error": "Invalid Chat ID. Use @username or numeric -100... ID."})
                return 1
            kwargs["chat_id"] = norm_c
    if "enabled" in payload:
        kwargs["enabled"] = bool(payload["enabled"])

    config = load_config(require_token=False)
    db = Database(config.database_path)
    await db.connect()
    try:
        updated = await db.update_required_group(group_id, **kwargs)
    finally:
        await db.close()

    if updated is None:
        _emit_json({"ok": False, "error": "Group not found."})
        return 1

    _emit_json({"ok": True, "data": asdict(updated)})
    return 0


async def cmd_group_delete(group_id_raw: str) -> int:
    if not group_id_raw.isdigit():
        _emit_json({"ok": False, "error": "Invalid group ID."})
        return 1
    config = load_config(require_token=False)
    db = Database(config.database_path)
    await db.connect()
    try:
        deleted = await db.delete_required_group(int(group_id_raw))
    finally:
        await db.close()

    if not deleted:
        _emit_json({"ok": False, "error": "Group not found."})
        return 1

    _emit_json({"ok": True, "data": {"deleted": True}})
    return 0


def main() -> int:
    sys.stdout = sys.stderr
    if len(sys.argv) < 2:
        _emit_json({"ok": False, "error": "Missing command"})
        return 1

    action = sys.argv[1]
    if action == "inspect" and len(sys.argv) >= 3:
        return asyncio.run(cmd_inspect(sys.argv[2]))
    if action == "download" and len(sys.argv) >= 4:
        return asyncio.run(cmd_download(sys.argv[2], sys.argv[3]))
    if action == "stats":
        return asyncio.run(cmd_stats())
    if action == "config_get":
        return asyncio.run(cmd_config_get())
    if action == "settings_save" and len(sys.argv) >= 3:
        return asyncio.run(cmd_settings_save(sys.argv[2]))
    if action == "group_add" and len(sys.argv) >= 3:
        return asyncio.run(cmd_group_add(sys.argv[2]))
    if action == "group_update" and len(sys.argv) >= 4:
        return asyncio.run(cmd_group_update(sys.argv[2], sys.argv[3]))
    if action == "group_delete" and len(sys.argv) >= 3:
        return asyncio.run(cmd_group_delete(sys.argv[2]))

    _emit_json({"ok": False, "error": "Invalid arguments"})
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
