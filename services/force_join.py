"""Force-join membership verification and Telegram group link normalization."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from database.db import BotSettings, Database, RequiredGroup
from utils.formatters import escape_html

logger = logging.getLogger(__name__)

_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,63}$")
_NUMERIC_CHAT_ID_RE = re.compile(r"^-?\d{5,20}$")


@dataclass(frozen=True)
class GroupCheckStatus:
    group: RequiredGroup
    state: str  # "joined" | "missing" | "unverified" | "error"
    detail: str | None = None


@dataclass(frozen=True)
class JoinCheckResult:
    unlocked: bool
    required_count: int
    joined_count: int
    total_enabled: int
    statuses: tuple[GroupCheckStatus, ...]
    settings: BotSettings


def normalize_telegram_link(raw: str) -> tuple[str | None, str | None]:
    """
    Validate a Telegram group/channel invite link or @username.
    Returns (normalized_url, auto_chat_id). Returns (None, None) if invalid.
    """
    text = (raw or "").strip()
    if not text:
        return None, None

    if text.startswith("@"):
        candidate = text[1:].strip()
        if _USERNAME_RE.match(candidate):
            return f"https://t.me/{candidate}", f"@{candidate}"
        return None, None

    if text.startswith("t.me/") or text.startswith("telegram.me/"):
        text = "https://" + text

    if text.startswith("tg://"):
        if "join?" in text.lower() or "resolve?" in text.lower():
            return text[:256], None
        return None, None

    parsed = urlparse(text)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None, None

    host = (parsed.hostname or "").lower().strip(".")
    if host not in {"t.me", "www.t.me", "telegram.me", "www.telegram.me", "telegram.dog"}:
        return None, None

    path = (parsed.path or "").strip("/")
    if not path:
        return None, None

    normalized_url = f"https://t.me/{path}"
    if parsed.query:
        normalized_url += f"?{parsed.query}"

    # Public username links (not private invite +hash, joinchat/, c/, addlist/, etc.)
    if (
        "/" not in path
        and not path.startswith("+")
        and path.lower() not in {"joinchat", "addlist", "s", "c", "share", "proxy"}
        and _USERNAME_RE.match(path)
    ):
        return normalized_url, f"@{path}"

    return normalized_url, None


def normalize_chat_id(raw: str | None) -> str | None:
    """Normalize a Telegram @username or numeric chat ID (-100...)."""
    if raw is None:
        return None
    text = raw.strip()
    if not text or text.lower() in {"skip", "none", "-", "clear"}:
        return None

    if _NUMERIC_CHAT_ID_RE.match(text):
        return text

    if text.startswith("@"):
        candidate = text[1:].strip()
        if _USERNAME_RE.match(candidate):
            return f"@{candidate}"
        return None

    _, auto_chat_id = normalize_telegram_link(text)
    if auto_chat_id:
        return auto_chat_id

    if _USERNAME_RE.match(text):
        return f"@{text}"

    return None


def _is_joined_member(member: Any) -> bool:
    status = str(getattr(member, "status", "")).lower()
    if status.startswith("chatmemberstatus."):
        status = status.split(".", 1)[1]
    if status in {"creator", "administrator", "member"}:
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    return False


async def check_user_membership(
    bot: Any,
    db: Database,
    user_id: int,
    config: Any | None = None,
) -> JoinCheckResult:
    """Check whether user_id satisfies the configured required groups policy."""
    settings = await db.get_bot_settings(config)
    groups = await db.list_required_groups(only_enabled=True)

    if not settings.force_join_enabled or not groups:
        return JoinCheckResult(
            unlocked=True,
            required_count=0,
            joined_count=0,
            total_enabled=len(groups),
            statuses=tuple(GroupCheckStatus(group=g, state="joined") for g in groups),
            settings=settings,
        )

    statuses: list[GroupCheckStatus] = []
    joined_count = 0
    verifiable_count = 0

    for group in groups:
        chat_ref: str | int | None = group.chat_id
        if not chat_ref:
            statuses.append(
                GroupCheckStatus(
                    group=group,
                    state="unverified",
                    detail="No chat ID configured",
                )
            )
            continue

        if isinstance(chat_ref, str) and _NUMERIC_CHAT_ID_RE.match(chat_ref):
            chat_ref = int(chat_ref)

        try:
            member = await bot.get_chat_member(chat_id=chat_ref, user_id=user_id)
            verifiable_count += 1
            if _is_joined_member(member):
                joined_count += 1
                statuses.append(GroupCheckStatus(group=group, state="joined"))
            else:
                statuses.append(GroupCheckStatus(group=group, state="missing"))
        except Exception as exc:
            err_text = str(exc).lower()
            if "user not found" in err_text or "participant_id_invalid" in err_text:
                verifiable_count += 1
                statuses.append(GroupCheckStatus(group=group, state="missing"))
            else:
                logger.warning(
                    "Force-join verification error for group %s (%s): %s",
                    group.id,
                    group.chat_id,
                    exc,
                )
                statuses.append(
                    GroupCheckStatus(
                        group=group,
                        state="error",
                        detail=str(exc)[:140],
                    )
                )

    if verifiable_count == 0:
        return JoinCheckResult(
            unlocked=True,
            required_count=0,
            joined_count=0,
            total_enabled=len(groups),
            statuses=tuple(statuses),
            settings=settings,
        )

    if settings.required_group_count <= 0:
        required_count = verifiable_count
    else:
        required_count = min(settings.required_group_count, verifiable_count)

    return JoinCheckResult(
        unlocked=joined_count >= required_count,
        required_count=required_count,
        joined_count=joined_count,
        total_enabled=len(groups),
        statuses=tuple(statuses),
        settings=settings,
    )


async def verify_bot_group_access(bot: Any, group: RequiredGroup) -> tuple[bool, str]:
    """Check whether the bot can access the chat and verify members."""
    if not group.chat_id:
        return (
            False,
            "No chat ID set for this private link. Add the bot as admin in the group and set its numeric Chat ID (e.g. -1001234567890).",
        )

    chat_ref: str | int = int(group.chat_id) if _NUMERIC_CHAT_ID_RE.match(group.chat_id) else group.chat_id
    try:
        chat = await bot.get_chat(chat_ref)
        me = await bot.get_me()
        bot_member = await bot.get_chat_member(chat_ref, me.id)
        status = str(getattr(bot_member, "status", "")).lower().split(".")[-1]
        chat_title = getattr(chat, "title", None) or str(group.chat_id)
        if status in {"administrator", "creator"}:
            return True, f"Connected to \"{chat_title}\" (Bot is {status}). Membership checks are active."
        return (
            False,
            f"Found \"{chat_title}\", but bot status is \"{status}\". Please promote the bot to Admin so membership verification works reliably.",
        )
    except Exception as exc:
        return False, f"Cannot verify access: {exc}"


def build_force_join_text(result: JoinCheckResult) -> str:
    """Build the Telegram HTML message shown when a user has not yet unlocked the bot."""
    base_msg = escape_html(result.settings.force_join_message)
    support = escape_html(result.settings.support_contact)
    return (
        f"{base_msg}\n\n"
        f"📊 <b>Progress:</b> <code>{result.joined_count} / {result.required_count}</code> required group(s) joined.\n"
        f"<i>Need help? Contact {support}</i>"
    )
