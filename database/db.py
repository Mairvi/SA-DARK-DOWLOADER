"""Asynchronous SQLite database layer powered by aiosqlite."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite


@dataclass(frozen=True)
class UserRecord:
    user_id: int
    username: str | None
    full_name: str
    is_banned: bool
    ban_reason: str | None
    joined_at: str
    last_active: str


@dataclass(frozen=True)
class UserStats:
    user_id: int
    total_downloads: int
    tiktok_downloads: int
    youtube_downloads: int
    mp3_downloads: int
    total_bytes: int
    joined_at: str
    last_active: str


DEFAULT_WELCOME_MESSAGE = (
    "👋 Welcome to SAHIL OFFICIAL DOWNLOADER!\n\n"
    "🎬 Download TikTok & YouTube videos easily.\n"
    "⚡ Fast processing\n"
    "🔥 High-quality downloads\n"
    "💎 Easy to use"
)

DEFAULT_FORCE_JOIN_MESSAGE = (
    "🔒 Access Locked — Join Required Groups\n\n"
    "To unlock SAHIL OFFICIAL DOWNLOADER, please join our required Telegram group(s) below and tap \"I Joined — Unlock Bot\"."
)


@dataclass(frozen=True)
class RequiredGroup:
    id: int
    title: str
    invite_link: str
    chat_id: str | None
    enabled: bool
    sort_order: int
    created_at: str


@dataclass(frozen=True)
class BotSettings:
    bot_name: str
    developer_username: str
    support_contact: str
    welcome_message: str
    force_join_enabled: bool
    required_group_count: int  # 0 means ALL enabled groups
    force_join_message: str
    maintenance_mode: bool


@dataclass(frozen=True)
class AdminStats:
    total_users: int
    active_users_24h: int
    active_users_7d: int
    banned_users: int
    total_downloads: int
    successful_downloads: int
    failed_downloads: int
    tiktok_downloads: int
    youtube_downloads: int
    mp3_downloads: int
    total_bytes: int
    maintenance_mode: bool
    force_join_enabled: bool = True
    required_group_count: int = 0
    total_groups: int = 0
    active_groups: int = 0


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Database:
    """Thread-safe async SQLite persistence manager."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.execute("PRAGMA synchronous=NORMAL;")
        await self._initialize_schema()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database connection has not been initialized.")
        return self._conn

    async def _initialize_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT NOT NULL DEFAULT 'Telegram User',
                is_banned INTEGER NOT NULL DEFAULT 0,
                ban_reason TEXT,
                joined_at TEXT NOT NULL,
                last_active TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                platform TEXT NOT NULL CHECK(platform IN ('tiktok', 'youtube')),
                content_type TEXT NOT NULL CHECK(content_type IN ('video', 'shorts', 'audio')),
                quality TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                file_size_bytes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK(status IN ('success', 'failed', 'cancelled')),
                error_message TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS required_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                invite_link TEXT NOT NULL,
                chat_id TEXT,
                enabled INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_users_last_active ON users(last_active);
            CREATE INDEX IF NOT EXISTS idx_users_banned ON users(is_banned);
            CREATE INDEX IF NOT EXISTS idx_downloads_user ON downloads(user_id);
            CREATE INDEX IF NOT EXISTS idx_downloads_platform ON downloads(platform, status);
            CREATE INDEX IF NOT EXISTS idx_downloads_created ON downloads(created_at);
            CREATE INDEX IF NOT EXISTS idx_required_groups_enabled ON required_groups(enabled, sort_order);
            """
        )
        default_settings = [
            ("maintenance_mode", "0"),
            ("force_join_enabled", "1"),
            ("required_group_count", "0"),
            ("welcome_message", DEFAULT_WELCOME_MESSAGE),
            ("force_join_message", DEFAULT_FORCE_JOIN_MESSAGE),
        ]
        await self.conn.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?);",
            default_settings,
        )
        await self.conn.commit()

    async def upsert_user(
        self,
        user_id: int,
        username: str | None,
        full_name: str,
    ) -> UserRecord:
        now = _utc_now_iso()
        clean_name = (full_name or "Telegram User").strip()[:128]
        clean_username = username.lstrip("@").strip()[:64] if username else None

        await self.conn.execute(
            """
            INSERT INTO users (user_id, username, full_name, is_banned, joined_at, last_active)
            VALUES (?, ?, ?, 0, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                last_active = excluded.last_active
            """,
            (user_id, clean_username, clean_name, now, now),
        )
        await self.conn.commit()
        user = await self.get_user(user_id)
        if user is None:
            raise RuntimeError(f"Failed to retrieve user {user_id} after upsert.")
        return user

    async def get_user(self, user_id: int) -> UserRecord | None:
        async with self.conn.execute(
            """
            SELECT user_id, username, full_name, is_banned, ban_reason, joined_at, last_active
            FROM users WHERE user_id = ?
            """,
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return UserRecord(
            user_id=int(row["user_id"]),
            username=row["username"],
            full_name=row["full_name"],
            is_banned=bool(row["is_banned"]),
            ban_reason=row["ban_reason"],
            joined_at=row["joined_at"],
            last_active=row["last_active"],
        )

    async def set_user_ban(
        self,
        user_id: int,
        banned: bool,
        reason: str | None = None,
    ) -> bool:
        now = _utc_now_iso()
        existing = await self.get_user(user_id)
        if existing is None:
            await self.conn.execute(
                """
                INSERT INTO users (user_id, username, full_name, is_banned, ban_reason, joined_at, last_active)
                VALUES (?, NULL, 'Unknown User', ?, ?, ?, ?)
                """,
                (user_id, int(banned), reason, now, now),
            )
        else:
            await self.conn.execute(
                "UPDATE users SET is_banned = ?, ban_reason = ? WHERE user_id = ?",
                (int(banned), reason if banned else None, user_id),
            )
        await self.conn.commit()
        return True

    async def is_user_banned(self, user_id: int) -> tuple[bool, str | None]:
        async with self.conn.execute(
            "SELECT is_banned, ban_reason FROM users WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return False, None
        return bool(row["is_banned"]), row["ban_reason"]

    async def log_download(
        self,
        *,
        user_id: int,
        platform: str,
        content_type: str,
        quality: str,
        title: str,
        url: str,
        file_size_bytes: int,
        status: str,
        error_message: str | None = None,
    ) -> None:
        now = _utc_now_iso()
        await self.conn.execute(
            """
            INSERT INTO downloads (
                user_id, platform, content_type, quality, title, url,
                file_size_bytes, status, error_message, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                platform,
                content_type,
                quality[:32],
                title[:255],
                url[:512],
                max(0, int(file_size_bytes)),
                status,
                error_message[:500] if error_message else None,
                now,
            ),
        )
        await self.conn.commit()

    async def get_user_stats(self, user_id: int) -> UserStats | None:
        user = await self.get_user(user_id)
        if user is None:
            return None
        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_downloads,
                COALESCE(SUM(CASE WHEN platform = 'tiktok' THEN 1 ELSE 0 END), 0) AS tiktok_downloads,
                COALESCE(SUM(CASE WHEN platform = 'youtube' THEN 1 ELSE 0 END), 0) AS youtube_downloads,
                COALESCE(SUM(CASE WHEN content_type = 'audio' THEN 1 ELSE 0 END), 0) AS mp3_downloads,
                COALESCE(SUM(file_size_bytes), 0) AS total_bytes
            FROM downloads
            WHERE user_id = ? AND status = 'success'
            """,
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return UserStats(
            user_id=user_id,
            total_downloads=int(row["total_downloads"]) if row else 0,
            tiktok_downloads=int(row["tiktok_downloads"]) if row else 0,
            youtube_downloads=int(row["youtube_downloads"]) if row else 0,
            mp3_downloads=int(row["mp3_downloads"]) if row else 0,
            total_bytes=int(row["total_bytes"]) if row else 0,
            joined_at=user.joined_at,
            last_active=user.last_active,
        )

    async def get_setting(self, key: str, default: str = "") -> str:
        async with self.conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            (key,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None or row["value"] is None:
            return default
        return str(row["value"])

    async def set_setting(self, key: str, value: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        await self.conn.commit()

    async def delete_setting(self, key: str) -> None:
        await self.conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        await self.conn.commit()

    async def get_bot_settings(self, config: Any | None = None) -> BotSettings:
        async with self.conn.execute("SELECT key, value FROM settings") as cursor:
            rows = await cursor.fetchall()
        raw = {str(r["key"]): str(r["value"]) for r in rows}

        fallback_name = getattr(config, "bot_name", "SAHIL OFFICIAL DOWNLOADER") if config else "SAHIL OFFICIAL DOWNLOADER"
        fallback_dev = getattr(config, "developer_username", "@sahilmairvi") if config else "@sahilmairvi"
        fallback_support = getattr(config, "support_contact", "@sahilmairvi") if config else "@sahilmairvi"

        try:
            req_count = max(0, int(raw.get("required_group_count", "0") or "0"))
        except ValueError:
            req_count = 0

        return BotSettings(
            bot_name=(raw.get("bot_name") or "").strip() or fallback_name,
            developer_username=(raw.get("developer_username") or "").strip() or fallback_dev,
            support_contact=(raw.get("support_contact") or "").strip() or fallback_support,
            welcome_message=(raw.get("welcome_message") or "").strip() or DEFAULT_WELCOME_MESSAGE,
            force_join_enabled=raw.get("force_join_enabled", "1") == "1",
            required_group_count=req_count,
            force_join_message=(raw.get("force_join_message") or "").strip() or DEFAULT_FORCE_JOIN_MESSAGE,
            maintenance_mode=raw.get("maintenance_mode", "0") == "1",
        )

    async def get_maintenance_mode(self) -> bool:
        return (await self.get_setting("maintenance_mode", "0")) == "1"

    async def set_maintenance_mode(self, enabled: bool) -> bool:
        await self.set_setting("maintenance_mode", "1" if enabled else "0")
        return enabled

    async def get_force_join_enabled(self) -> bool:
        return (await self.get_setting("force_join_enabled", "1")) == "1"

    async def set_force_join_enabled(self, enabled: bool) -> bool:
        await self.set_setting("force_join_enabled", "1" if enabled else "0")
        return enabled

    async def get_required_group_count(self) -> int:
        raw = await self.get_setting("required_group_count", "0")
        try:
            return max(0, int(raw))
        except ValueError:
            return 0

    async def set_required_group_count(self, count: int) -> int:
        safe = max(0, int(count))
        await self.set_setting("required_group_count", str(safe))
        return safe

    @staticmethod
    def _row_to_group(row: aiosqlite.Row) -> RequiredGroup:
        return RequiredGroup(
            id=int(row["id"]),
            title=str(row["title"]),
            invite_link=str(row["invite_link"]),
            chat_id=str(row["chat_id"]) if row["chat_id"] else None,
            enabled=bool(row["enabled"]),
            sort_order=int(row["sort_order"]),
            created_at=str(row["created_at"]),
        )

    async def list_required_groups(self, *, only_enabled: bool = False) -> list[RequiredGroup]:
        if only_enabled:
            query = (
                "SELECT id, title, invite_link, chat_id, enabled, sort_order, created_at "
                "FROM required_groups WHERE enabled = 1 ORDER BY sort_order ASC, id ASC"
            )
        else:
            query = (
                "SELECT id, title, invite_link, chat_id, enabled, sort_order, created_at "
                "FROM required_groups ORDER BY sort_order ASC, id ASC"
            )
        async with self.conn.execute(query) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_group(row) for row in rows]

    async def get_required_group(self, group_id: int) -> RequiredGroup | None:
        async with self.conn.execute(
            """
            SELECT id, title, invite_link, chat_id, enabled, sort_order, created_at
            FROM required_groups WHERE id = ?
            """,
            (group_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_group(row) if row is not None else None

    async def add_required_group(
        self,
        *,
        title: str,
        invite_link: str,
        chat_id: str | None = None,
        enabled: bool = True,
    ) -> RequiredGroup:
        now = _utc_now_iso()
        async with self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM required_groups"
        ) as cursor:
            row = await cursor.fetchone()
        next_order = int(row["next_order"]) if row else 1
        clean_title = title.strip()[:64] or "Required Group"
        clean_link = invite_link.strip()[:256]
        clean_chat = chat_id.strip()[:128] if chat_id and chat_id.strip() else None

        cursor = await self.conn.execute(
            """
            INSERT INTO required_groups (title, invite_link, chat_id, enabled, sort_order, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (clean_title, clean_link, clean_chat, int(enabled), next_order, now),
        )
        await self.conn.commit()
        group_id = int(cursor.lastrowid)
        created = await self.get_required_group(group_id)
        if created is None:
            raise RuntimeError("Failed to retrieve required group after insert.")
        return created

    async def update_required_group(
        self,
        group_id: int,
        *,
        title: str | None = None,
        invite_link: str | None = None,
        chat_id: Any = ...,
        enabled: bool | None = None,
    ) -> RequiredGroup | None:
        existing = await self.get_required_group(group_id)
        if existing is None:
            return None

        new_title = title.strip()[:64] if title is not None and title.strip() else existing.title
        new_link = invite_link.strip()[:256] if invite_link is not None and invite_link.strip() else existing.invite_link
        if chat_id is ...:
            new_chat = existing.chat_id
        elif chat_id is None or (isinstance(chat_id, str) and not chat_id.strip()):
            new_chat = None
        else:
            new_chat = str(chat_id).strip()[:128]
        new_enabled = int(existing.enabled if enabled is None else enabled)

        await self.conn.execute(
            """
            UPDATE required_groups
            SET title = ?, invite_link = ?, chat_id = ?, enabled = ?
            WHERE id = ?
            """,
            (new_title, new_link, new_chat, new_enabled, group_id),
        )
        await self.conn.commit()
        return await self.get_required_group(group_id)

    async def delete_required_group(self, group_id: int) -> bool:
        cursor = await self.conn.execute(
            "DELETE FROM required_groups WHERE id = ?",
            (group_id,),
        )
        await self.conn.commit()
        return (cursor.rowcount or 0) > 0

    async def get_admin_stats(self) -> AdminStats:
        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_users,
                COALESCE(SUM(CASE WHEN last_active >= datetime('now', '-1 day') THEN 1 ELSE 0 END), 0) AS active_24h,
                COALESCE(SUM(CASE WHEN last_active >= datetime('now', '-7 day') THEN 1 ELSE 0 END), 0) AS active_7d,
                COALESCE(SUM(CASE WHEN is_banned = 1 THEN 1 ELSE 0 END), 0) AS banned_users
            FROM users
            """
        ) as cursor:
            u_row = await cursor.fetchone()

        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_downloads,
                COALESCE(SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END), 0) AS successful_downloads,
                COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_downloads,
                COALESCE(SUM(CASE WHEN status = 'success' AND platform = 'tiktok' THEN 1 ELSE 0 END), 0) AS tiktok_downloads,
                COALESCE(SUM(CASE WHEN status = 'success' AND platform = 'youtube' THEN 1 ELSE 0 END), 0) AS youtube_downloads,
                COALESCE(SUM(CASE WHEN status = 'success' AND content_type = 'audio' THEN 1 ELSE 0 END), 0) AS mp3_downloads,
                COALESCE(SUM(CASE WHEN status = 'success' THEN file_size_bytes ELSE 0 END), 0) AS total_bytes
            FROM downloads
            """
        ) as cursor:
            d_row = await cursor.fetchone()

        maintenance = await self.get_maintenance_mode()
        force_join_enabled = await self.get_force_join_enabled()
        req_count = await self.get_required_group_count()
        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_groups,
                COALESCE(SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END), 0) AS active_groups
            FROM required_groups
            """
        ) as cursor:
            g_row = await cursor.fetchone()

        return AdminStats(
            total_users=int(u_row["total_users"]) if u_row else 0,
            active_users_24h=int(u_row["active_24h"]) if u_row else 0,
            active_users_7d=int(u_row["active_7d"]) if u_row else 0,
            banned_users=int(u_row["banned_users"]) if u_row else 0,
            total_downloads=int(d_row["total_downloads"]) if d_row else 0,
            successful_downloads=int(d_row["successful_downloads"]) if d_row else 0,
            failed_downloads=int(d_row["failed_downloads"]) if d_row else 0,
            tiktok_downloads=int(d_row["tiktok_downloads"]) if d_row else 0,
            youtube_downloads=int(d_row["youtube_downloads"]) if d_row else 0,
            mp3_downloads=int(d_row["mp3_downloads"]) if d_row else 0,
            total_bytes=int(d_row["total_bytes"]) if d_row else 0,
            maintenance_mode=maintenance,
            force_join_enabled=force_join_enabled,
            required_group_count=req_count,
            total_groups=int(g_row["total_groups"]) if g_row else 0,
            active_groups=int(g_row["active_groups"]) if g_row else 0,
        )

    async def get_recent_downloads(self, limit: int = 10) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT d.id, d.user_id, u.username, d.platform, d.content_type, d.quality,
                   d.title, d.file_size_bytes, d.status, d.created_at
            FROM downloads d
            LEFT JOIN users u ON d.user_id = u.user_id
            ORDER BY d.id DESC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def get_broadcast_user_ids(self) -> list[int]:
        async with self.conn.execute(
            "SELECT user_id FROM users WHERE is_banned = 0 ORDER BY last_active DESC"
        ) as cursor:
            rows = await cursor.fetchall()
        return [int(row["user_id"]) for row in rows]

    async def get_recent_users(self, limit: int = 15) -> list[UserRecord]:
        async with self.conn.execute(
            """
            SELECT user_id, username, full_name, is_banned, ban_reason, joined_at, last_active
            FROM users
            ORDER BY last_active DESC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            UserRecord(
                user_id=int(row["user_id"]),
                username=row["username"],
                full_name=row["full_name"],
                is_banned=bool(row["is_banned"]),
                ban_reason=row["ban_reason"],
                joined_at=row["joined_at"],
                last_active=row["last_active"],
            )
            for row in rows
        ]
