"""Inline keyboard builders and typed CallbackData factories."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.db import BotSettings, RequiredGroup
from services.downloader import QualityOption
from services.force_join import JoinCheckResult
from utils.formatters import format_bytes


class MenuCallback(CallbackData, prefix="menu"):
    action: str


class DownloadCallback(CallbackData, prefix="dl"):
    token: str
    quality: str


class ActiveJobCallback(CallbackData, prefix="job"):
    action: str


class ForceJoinCallback(CallbackData, prefix="fg"):
    action: str


class AdminCallback(CallbackData, prefix="adm"):
    action: str


class GroupAdminCallback(CallbackData, prefix="grp"):
    action: str
    group_id: int = 0


class SettingAdminCallback(CallbackData, prefix="set"):
    key: str


def main_menu_keyboard(*, is_admin: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🎵 TikTok Downloader",
            callback_data=MenuCallback(action="tiktok").pack(),
        ),
        InlineKeyboardButton(
            text="▶️ YouTube Downloader",
            callback_data=MenuCallback(action="youtube").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="📊 My Statistics",
            callback_data=MenuCallback(action="stats").pack(),
        ),
        InlineKeyboardButton(
            text="ℹ️ Help & Support",
            callback_data=MenuCallback(action="help").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="👨‍💻 Developer",
            callback_data=MenuCallback(action="developer").pack(),
        ),
    )
    if is_admin:
        builder.row(
            InlineKeyboardButton(
                text="🛡️ Admin Panel",
                callback_data=AdminCallback(action="panel").pack(),
            )
        )
    return builder.as_markup()


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Menu",
            callback_data=MenuCallback(action="home").pack(),
        )
    )
    return builder.as_markup()


def force_join_keyboard(result: JoinCheckResult) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for item in result.statuses:
        if item.state == "error":
            continue
        icon = "✅" if item.state == "joined" else "➕"
        builder.row(
            InlineKeyboardButton(
                text=f"{icon} Join {item.group.title}",
                url=item.group.invite_link,
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="✅ I Joined — Unlock Bot",
            callback_data=ForceJoinCallback(action="verify").pack(),
        )
    )
    return builder.as_markup()


def quality_selection_keyboard(
    token: str,
    options: tuple[QualityOption, ...],
    *,
    max_file_size_bytes: int,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for opt in options:
        icon = "🎧" if opt.is_audio else ("💧" if opt.key == "tt_nowm" else "🏷️" if opt.key == "tt_wm" else "🎬")
        size_part = f" · ~{format_bytes(opt.estimated_bytes)}" if opt.estimated_bytes else ""
        limit_warn = (
            " ⚠️ >Limit"
            if opt.estimated_bytes and opt.estimated_bytes > max_file_size_bytes
            else ""
        )
        builder.row(
            InlineKeyboardButton(
                text=f"{icon} {opt.label}{size_part}{limit_warn}",
                callback_data=DownloadCallback(token=token, quality=opt.key).pack(),
            )
        )

    builder.row(
        InlineKeyboardButton(
            text="❌ Cancel",
            callback_data=DownloadCallback(token=token, quality="cancel").pack(),
        )
    )
    return builder.as_markup()


def active_job_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🛑 Cancel Download",
            callback_data=ActiveJobCallback(action="cancel").pack(),
        )
    )
    return builder.as_markup()


def admin_panel_keyboard(*, maintenance_mode: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    maint_label = "🔧 Maintenance: ON" if maintenance_mode else "🔧 Maintenance: OFF"
    builder.row(
        InlineKeyboardButton(
            text="🔒 Required Groups",
            callback_data=GroupAdminCallback(action="list", group_id=0).pack(),
        ),
        InlineKeyboardButton(
            text="⚙️ Bot Settings",
            callback_data=AdminCallback(action="settings").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="📈 Download Stats",
            callback_data=AdminCallback(action="recent_downloads").pack(),
        ),
        InlineKeyboardButton(
            text="👥 Users List",
            callback_data=AdminCallback(action="users").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="📢 Broadcast",
            callback_data=AdminCallback(action="broadcast").pack(),
        ),
        InlineKeyboardButton(
            text=maint_label,
            callback_data=AdminCallback(action="maintenance").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🚫 Ban User",
            callback_data=AdminCallback(action="ban").pack(),
        ),
        InlineKeyboardButton(
            text="✅ Unban User",
            callback_data=AdminCallback(action="unban").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🔄 Refresh",
            callback_data=AdminCallback(action="panel").pack(),
        ),
        InlineKeyboardButton(
            text="⬅️ Main Menu",
            callback_data=MenuCallback(action="home").pack(),
        ),
    )
    return builder.as_markup()


def groups_manager_keyboard(
    groups: list[RequiredGroup],
    *,
    force_join_enabled: bool,
    required_group_count: int,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    gate_label = "🔒 Lock Gate: ON" if force_join_enabled else "🔓 Lock Gate: OFF"
    req_label = (
        "🔢 Need: ALL Groups"
        if required_group_count <= 0
        else f"🔢 Need: {required_group_count} Group(s)"
    )
    builder.row(
        InlineKeyboardButton(
            text=gate_label,
            callback_data=GroupAdminCallback(action="toggle_gate", group_id=0).pack(),
        ),
        InlineKeyboardButton(
            text=req_label,
            callback_data=GroupAdminCallback(action="set_count", group_id=0).pack(),
        ),
    )
    for grp in groups:
        status_icon = "🟢" if grp.enabled else "⚪"
        verified_icon = "" if grp.chat_id else " ⚠️"
        builder.row(
            InlineKeyboardButton(
                text=f"{status_icon} {grp.title}{verified_icon}",
                callback_data=GroupAdminCallback(action="view", group_id=grp.id).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="➕ Add Required Group",
            callback_data=GroupAdminCallback(action="add", group_id=0).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Admin Panel",
            callback_data=AdminCallback(action="panel").pack(),
        )
    )
    return builder.as_markup()


def group_detail_keyboard(group: RequiredGroup) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    toggle_text = "⏸️ Disable Group" if group.enabled else "▶️ Enable Group"
    builder.row(
        InlineKeyboardButton(
            text="✏️ Edit Title",
            callback_data=GroupAdminCallback(action="edit_title", group_id=group.id).pack(),
        ),
        InlineKeyboardButton(
            text="🔗 Edit Link",
            callback_data=GroupAdminCallback(action="edit_link", group_id=group.id).pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🆔 Edit Chat ID",
            callback_data=GroupAdminCallback(action="edit_chat", group_id=group.id).pack(),
        ),
        InlineKeyboardButton(
            text=toggle_text,
            callback_data=GroupAdminCallback(action="toggle", group_id=group.id).pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🧪 Test Bot Access",
            callback_data=GroupAdminCallback(action="test", group_id=group.id).pack(),
        ),
        InlineKeyboardButton(
            text="🗑️ Delete Group",
            callback_data=GroupAdminCallback(action="delete", group_id=group.id).pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Groups",
            callback_data=GroupAdminCallback(action="list", group_id=0).pack(),
        )
    )
    return builder.as_markup()


def required_count_keyboard(total_enabled: int, current_count: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    all_label = "✅ ALL Enabled Groups" if current_count <= 0 else "ALL Enabled Groups"
    builder.row(
        InlineKeyboardButton(
            text=all_label,
            callback_data=GroupAdminCallback(action="apply_count", group_id=0).pack(),
        )
    )
    max_buttons = max(3, min(total_enabled, 6))
    row_buttons: list[InlineKeyboardButton] = []
    for n in range(1, max_buttons + 1):
        prefix = "✅ " if current_count == n else ""
        row_buttons.append(
            InlineKeyboardButton(
                text=f"{prefix}{n}",
                callback_data=GroupAdminCallback(action="apply_count", group_id=n).pack(),
            )
        )
    if row_buttons:
        builder.row(*row_buttons)
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Groups",
            callback_data=GroupAdminCallback(action="list", group_id=0).pack(),
        )
    )
    return builder.as_markup()


def bot_settings_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🤖 Edit Bot Name",
            callback_data=SettingAdminCallback(key="bot_name").pack(),
        ),
        InlineKeyboardButton(
            text="💬 Edit Support Username",
            callback_data=SettingAdminCallback(key="support_contact").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="👨‍💻 Edit Developer Username",
            callback_data=SettingAdminCallback(key="developer_username").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="👋 Edit Welcome Message",
            callback_data=SettingAdminCallback(key="welcome_message").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🔒 Edit Join-Lock Message",
            callback_data=SettingAdminCallback(key="force_join_message").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Admin Panel",
            callback_data=AdminCallback(action="panel").pack(),
        )
    )
    return builder.as_markup()


def back_to_groups_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Groups",
            callback_data=GroupAdminCallback(action="list", group_id=0).pack(),
        )
    )
    return builder.as_markup()


def back_to_settings_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Settings",
            callback_data=AdminCallback(action="settings").pack(),
        )
    )
    return builder.as_markup()


def back_to_admin_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Back to Admin Panel",
            callback_data=AdminCallback(action="panel").pack(),
        )
    )
    return builder.as_markup()


def broadcast_confirm_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✅ Send Broadcast",
            callback_data=AdminCallback(action="broadcast_confirm").pack(),
        ),
        InlineKeyboardButton(
            text="❌ Cancel",
            callback_data=AdminCallback(action="broadcast_cancel").pack(),
        ),
    )
    return builder.as_markup()
