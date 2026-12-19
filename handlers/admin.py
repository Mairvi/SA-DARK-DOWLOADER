"""Admin-only panel, statistics, broadcast, user ban/unban, maintenance, force-join groups, and live bot settings."""

from __future__ import annotations

import asyncio
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import BotConfig
from database.db import BotSettings, Database, RequiredGroup
from keyboards.inline import (
    AdminCallback,
    GroupAdminCallback,
    SettingAdminCallback,
    admin_panel_keyboard,
    back_to_admin_keyboard,
    back_to_groups_keyboard,
    back_to_settings_keyboard,
    bot_settings_keyboard,
    broadcast_confirm_keyboard,
    group_detail_keyboard,
    groups_manager_keyboard,
    required_count_keyboard,
)
from services.force_join import (
    normalize_chat_id,
    normalize_telegram_link,
    verify_bot_group_access,
)
from services.queue_manager import QueueManager
from utils.formatters import escape_html, format_bytes

logger = logging.getLogger(__name__)


class AdminFilter(BaseFilter):
    """Allows access strictly to configured ADMIN_IDS and ADMIN_USERNAMES."""

    async def __call__(self, event: Message | CallbackQuery, config: BotConfig) -> bool:
        user = event.from_user
        return bool(user and config.is_admin(user.id, user.username))


class AdminStates(StatesGroup):
    waiting_broadcast_message = State()
    waiting_broadcast_confirm = State()
    waiting_ban_user_id = State()
    waiting_unban_user_id = State()
    waiting_group_link = State()
    waiting_group_title = State()
    waiting_group_chat_id = State()
    waiting_edit_group_title = State()
    waiting_edit_group_link = State()
    waiting_edit_group_chat = State()
    waiting_required_count = State()
    waiting_setting_value = State()


SETTING_LABELS: dict[str, tuple[str, str]] = {
    "bot_name": (
        "Bot Name",
        "Send the new Bot Name to display in help, developer info, and download captions.",
    ),
    "support_contact": (
        "Support Username",
        "Send the new Support username or contact (e.g. <code>@sahilmairvi</code>).",
    ),
    "developer_username": (
        "Developer Username",
        "Send the new Developer username (e.g. <code>@sahilmairvi</code>).",
    ),
    "welcome_message": (
        "Welcome Message",
        "Send the new Welcome Message shown on /start and after users unlock the bot.",
    ),
    "force_join_message": (
        "Join-Lock Message",
        "Send the message shown when non-admin users must join your required groups to unlock the bot.",
    ),
}

router = Router(name="admin_panel")
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())


async def _build_admin_dashboard_text(
    db: Database,
    queue_manager: QueueManager,
    config: BotConfig,
) -> str:
    stats = await db.get_admin_stats()
    settings = await db.get_bot_settings(config)
    maint_text = "🟡 ENABLED" if stats.maintenance_mode else "🟢 DISABLED"
    gate_text = "🔒 ON" if stats.force_join_enabled else "🔓 OFF"
    req_label = "ALL" if stats.required_group_count <= 0 else str(stats.required_group_count)
    return (
        f"🛡️ <b>{escape_html(settings.bot_name)} — Admin Panel</b>\n\n"
        "<b>👥 Users Overview</b>\n"
        f"• Total Users: <code>{stats.total_users}</code>\n"
        f"• Active (24h): <code>{stats.active_users_24h}</code>\n"
        f"• Active (7d): <code>{stats.active_users_7d}</code>\n"
        f"• Banned Users: <code>{stats.banned_users}</code>\n\n"
        "<b>📥 Download Analytics</b>\n"
        f"• Total Requests: <code>{stats.total_downloads}</code>\n"
        f"• Successful: <code>{stats.successful_downloads}</code> | Failed: <code>{stats.failed_downloads}</code>\n"
        f"• TikTok Downloads: <code>{stats.tiktok_downloads}</code>\n"
        f"• YouTube Downloads: <code>{stats.youtube_downloads}</code>\n"
        f"• MP3 Extractions: <code>{stats.mp3_downloads}</code>\n"
        f"• Total Data Served: <code>{format_bytes(stats.total_bytes)}</code>\n\n"
        "<b>🔒 Force-Join &amp; Settings</b>\n"
        f"• Lock Gate: <b>{gate_text}</b> (Need: <code>{req_label}</code> of <code>{stats.active_groups}</code> active)\n"
        f"• Support: <code>{escape_html(settings.support_contact)}</code>\n"
        f"• Developer: <code>{escape_html(settings.developer_username)}</code>\n\n"
        "<b>⚙️ System Status</b>\n"
        f"• Active Jobs: <code>{queue_manager.active_count}</code> (Queued: <code>{queue_manager.waiting_count}</code>)\n"
        f"• Maintenance Mode: <b>{maint_text}</b>"
    )


async def _render_groups_overview(db: Database) -> tuple[str, list[RequiredGroup], bool, int]:
    groups = await db.list_required_groups(only_enabled=False)
    gate_enabled = await db.get_force_join_enabled()
    req_count = await db.get_required_group_count()
    active_count = sum(1 for g in groups if g.enabled)
    req_label = "ALL enabled" if req_count <= 0 else f"{req_count} of {active_count} enabled"

    lines = [
        "🔒 <b>Required Groups Manager</b>\n",
        f"• Lock Gate: <b>{'ENABLED' if gate_enabled else 'DISABLED'}</b>",
        f"• Groups Required to Unlock: <b>{req_label}</b>",
        f"• Total Configured: <code>{len(groups)}</code> (Active: <code>{active_count}</code>)\n",
    ]
    if not groups:
        lines.append("<i>No groups added yet. Tap \"➕ Add Required Group\" to lock the bot until users join.</i>")
    else:
        for idx, grp in enumerate(groups, start=1):
            st = "🟢 ON" if grp.enabled else "⚪ OFF"
            chat_txt = escape_html(grp.chat_id) if grp.chat_id else "⚠️ No Chat ID (add bot as admin + set ID)"
            lines.append(
                f"{idx}. <b>{escape_html(grp.title)}</b> [{st}]\n"
                f"   🔗 {escape_html(grp.invite_link)}\n"
                f"   🆔 <code>{chat_txt}</code>"
            )
        lines.append(
            "\n<i>Tip: Promote this bot to <b>Admin</b> inside each group/channel so Telegram lets it verify membership.</i>"
        )
    return "\n".join(lines), groups, gate_enabled, req_count


def _build_group_detail_text(group: RequiredGroup) -> str:
    st = "🟢 Enabled" if group.enabled else "⚪ Disabled"
    chat_txt = escape_html(group.chat_id) if group.chat_id else "Not set (private link cannot be verified via API until numeric -100... ID is set)"
    return (
        f"🔒 <b>Group Details</b>\n\n"
        f"• <b>Title:</b> {escape_html(group.title)}\n"
        f"• <b>Status:</b> {st}\n"
        f"• <b>Invite Link:</b> {escape_html(group.invite_link)}\n"
        f"• <b>Chat ID:</b> <code>{chat_txt}</code>\n\n"
        "<i>Use the buttons below to edit, test bot admin access, enable/disable, or delete this group.</i>"
    )


def _build_settings_overview_text(settings: BotSettings) -> str:
    welcome_preview = settings.welcome_message.replace("\n", " ")
    if len(welcome_preview) > 100:
        welcome_preview = welcome_preview[:100] + "..."
    lock_preview = settings.force_join_message.replace("\n", " ")
    if len(lock_preview) > 100:
        lock_preview = lock_preview[:100] + "..."
    return (
        "⚙️ <b>Live Bot Settings</b>\n\n"
        f"• <b>Bot Name:</b> {escape_html(settings.bot_name)}\n"
        f"• <b>Support Username:</b> <code>{escape_html(settings.support_contact)}</code>\n"
        f"• <b>Developer Username:</b> <code>{escape_html(settings.developer_username)}</code>\n"
        f"• <b>Welcome Message:</b> <i>{escape_html(welcome_preview)}</i>\n"
        f"• <b>Join-Lock Message:</b> <i>{escape_html(lock_preview)}</i>\n\n"
        "<i>Changes apply immediately across the bot without restarting.</i>"
    )


@router.message(Command("admin"))
async def cmd_admin(
    message: Message,
    state: FSMContext,
    db: Database,
    queue_manager: QueueManager,
    config: BotConfig,
) -> None:
    await state.clear()
    stats = await db.get_admin_stats()
    text = await _build_admin_dashboard_text(db, queue_manager, config)
    await message.answer(
        text,
        reply_markup=admin_panel_keyboard(maintenance_mode=stats.maintenance_mode),
    )


@router.message(Command("groups"))
async def cmd_groups(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    text, groups, gate_enabled, req_count = await _render_groups_overview(db)
    await message.answer(
        text,
        reply_markup=groups_manager_keyboard(
            groups,
            force_join_enabled=gate_enabled,
            required_group_count=req_count,
        ),
        disable_web_page_preview=True,
    )


@router.message(Command("settings"))
async def cmd_settings(
    message: Message,
    state: FSMContext,
    db: Database,
    config: BotConfig,
) -> None:
    await state.clear()
    settings = await db.get_bot_settings(config)
    await message.answer(
        _build_settings_overview_text(settings),
        reply_markup=bot_settings_keyboard(settings),
    )


@router.message(Command("maintenance"))
async def cmd_maintenance(message: Message, db: Database) -> None:
    current = await db.get_maintenance_mode()
    updated = await db.set_maintenance_mode(not current)
    label = "ENABLED 🔧" if updated else "DISABLED ✅"
    await message.answer(
        f"Maintenance mode is now <b>{label}</b>.",
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(Command("ban"))
async def cmd_ban(message: Message, db: Database, config: BotConfig) -> None:
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await message.answer("Usage: <code>/ban &lt;user_id&gt; [optional reason]</code>")
        return
    target_id = int(parts[1])
    if target_id in config.admin_ids:
        await message.answer("⚠️ Cannot ban an administrator.")
        return
    reason = parts[2].strip() if len(parts) > 2 else "Banned by administrator"
    await db.set_user_ban(target_id, True, reason=reason)
    await message.answer(
        f"🚫 User <code>{target_id}</code> has been <b>banned</b>.\nReason: <i>{escape_html(reason)}</i>",
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(Command("unban"))
async def cmd_unban(message: Message, db: Database) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await message.answer("Usage: <code>/unban &lt;user_id&gt;</code>")
        return
    target_id = int(parts[1])
    await db.set_user_ban(target_id, False, reason=None)
    await message.answer(
        f"✅ User <code>{target_id}</code> has been <b>unbanned</b>.",
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_broadcast_message)
    await message.answer(
        "📢 <b>Broadcast Composer</b>\n\n"
        "Send the text, photo, or video message you want to broadcast to all active users.\n"
        "Send /cancel at any time to abort.",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(AdminCallback.filter(F.action == "panel"))
async def cb_admin_panel(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    queue_manager: QueueManager,
    config: BotConfig,
) -> None:
    await state.clear()
    stats = await db.get_admin_stats()
    text = await _build_admin_dashboard_text(db, queue_manager, config)
    if callback.message:
        try:
            await callback.message.edit_text(
                text,
                reply_markup=admin_panel_keyboard(maintenance_mode=stats.maintenance_mode),
            )
        except Exception:
            await callback.message.answer(
                text,
                reply_markup=admin_panel_keyboard(maintenance_mode=stats.maintenance_mode),
            )
    await callback.answer()


@router.callback_query(AdminCallback.filter(F.action == "maintenance"))
async def cb_toggle_maintenance(
    callback: CallbackQuery,
    db: Database,
    queue_manager: QueueManager,
    config: BotConfig,
) -> None:
    current = await db.get_maintenance_mode()
    updated = await db.set_maintenance_mode(not current)
    text = await _build_admin_dashboard_text(db, queue_manager, config)
    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=admin_panel_keyboard(maintenance_mode=updated),
        )
    await callback.answer(
        f"Maintenance mode {'enabled' if updated else 'disabled'}.",
        show_alert=False,
    )


# ---------------------------------------------------------------------------
# Required Groups (Force-Join) Admin Handlers
# ---------------------------------------------------------------------------


@router.callback_query(GroupAdminCallback.filter(F.action == "list"))
async def cb_groups_list(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    text, groups, gate_enabled, req_count = await _render_groups_overview(db)
    if callback.message:
        try:
            await callback.message.edit_text(
                text,
                reply_markup=groups_manager_keyboard(
                    groups,
                    force_join_enabled=gate_enabled,
                    required_group_count=req_count,
                ),
                disable_web_page_preview=True,
            )
        except Exception:
            await callback.message.answer(
                text,
                reply_markup=groups_manager_keyboard(
                    groups,
                    force_join_enabled=gate_enabled,
                    required_group_count=req_count,
                ),
                disable_web_page_preview=True,
            )
    await callback.answer()


@router.callback_query(GroupAdminCallback.filter(F.action == "toggle_gate"))
async def cb_groups_toggle_gate(callback: CallbackQuery, db: Database) -> None:
    current = await db.get_force_join_enabled()
    updated = await db.set_force_join_enabled(not current)
    text, groups, gate_enabled, req_count = await _render_groups_overview(db)
    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=groups_manager_keyboard(
                groups,
                force_join_enabled=gate_enabled,
                required_group_count=req_count,
            ),
            disable_web_page_preview=True,
        )
    await callback.answer(f"Force-Join lock {'ENABLED' if updated else 'DISABLED'}.")


@router.callback_query(GroupAdminCallback.filter(F.action == "set_count"))
async def cb_groups_set_count_prompt(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
) -> None:
    enabled_groups = await db.list_required_groups(only_enabled=True)
    current = await db.get_required_group_count()
    await state.set_state(AdminStates.waiting_required_count)
    label = "ALL enabled groups" if current <= 0 else f"{current} group(s)"
    if callback.message:
        await callback.message.edit_text(
            "🔢 <b>How Many Groups Must Users Join?</b>\n\n"
            f"• Currently required: <b>{label}</b>\n"
            f"• Active groups configured: <code>{len(enabled_groups)}</code>\n\n"
            "Tap a button below, or type a number (send <code>0</code> for ALL enabled groups).",
            reply_markup=required_count_keyboard(len(enabled_groups), current),
        )
    await callback.answer()


@router.callback_query(GroupAdminCallback.filter(F.action == "apply_count"))
async def cb_groups_apply_count(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    saved = await db.set_required_group_count(callback_data.group_id)
    text, groups, gate_enabled, req_count = await _render_groups_overview(db)
    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=groups_manager_keyboard(
                groups,
                force_join_enabled=gate_enabled,
                required_group_count=req_count,
            ),
            disable_web_page_preview=True,
        )
    label = "ALL enabled groups" if saved <= 0 else f"{saved} group(s)"
    await callback.answer(f"Required count set to {label}.")


@router.message(AdminStates.waiting_required_count)
async def handle_required_count_input(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("⚠️ Send a whole number (e.g. <code>0</code> for ALL, or <code>1</code>, <code>2</code>, <code>3</code>).")
        return
    saved = await db.set_required_group_count(int(raw))
    await state.clear()
    text, groups, gate_enabled, req_count = await _render_groups_overview(db)
    label = "ALL enabled groups" if saved <= 0 else f"{saved} group(s)"
    await message.answer(
        f"✅ Updated: users must join <b>{label}</b>.\n\n" + text,
        reply_markup=groups_manager_keyboard(
            groups,
            force_join_enabled=gate_enabled,
            required_group_count=req_count,
        ),
        disable_web_page_preview=True,
    )


@router.callback_query(GroupAdminCallback.filter(F.action == "add"))
async def cb_groups_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_group_link)
    if callback.message:
        await callback.message.edit_text(
            "➕ <b>Add Required Group / Channel (Step 1/3)</b>\n\n"
            "Send the Telegram group or channel link (or <code>@username</code>):\n"
            "• Public: <code>https://t.me/mygroup</code> or <code>@mygroup</code>\n"
            "• Private: <code>https://t.me/+AbCdEfGhIjKl</code>\n\n"
            "Send /cancel to abort.",
            reply_markup=back_to_groups_keyboard(),
            disable_web_page_preview=True,
        )
    await callback.answer()


@router.message(AdminStates.waiting_group_link)
async def handle_new_group_link(message: Message, state: FSMContext) -> None:
    link, auto_chat = normalize_telegram_link(message.text or "")
    if not link:
        await message.answer(
            "⚠️ Invalid Telegram link. Please send a valid <code>https://t.me/...</code> link or <code>@username</code>."
        )
        return
    await state.update_data(new_group_link=link, new_group_chat_id=auto_chat)
    await state.set_state(AdminStates.waiting_group_title)
    hint = f"\nAuto-detected Chat ID: <code>{escape_html(auto_chat)}</code>" if auto_chat else ""
    await message.answer(
        "➕ <b>Add Required Group / Channel (Step 2/3)</b>\n\n"
        f"Link saved: {escape_html(link)}{hint}\n\n"
        "Now send a short button title (e.g. <code>Official Group</code> or <code>Updates Channel</code>).",
        reply_markup=back_to_groups_keyboard(),
        disable_web_page_preview=True,
    )


@router.message(AdminStates.waiting_group_title)
async def handle_new_group_title(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    title = (message.text or "").strip()
    if not title:
        await message.answer("⚠️ Please send a non-empty button title.")
        return
    data = await state.get_data()
    link = str(data.get("new_group_link") or "")
    auto_chat = data.get("new_group_chat_id")

    if auto_chat:
        grp = await db.add_required_group(title=title, invite_link=link, chat_id=str(auto_chat))
        await state.clear()
        await message.answer(
            f"✅ <b>Group Added!</b>\n\n{_build_group_detail_text(grp)}",
            reply_markup=group_detail_keyboard(grp),
            disable_web_page_preview=True,
        )
        return

    await state.update_data(new_group_title=title)
    await state.set_state(AdminStates.waiting_group_chat_id)
    await message.answer(
        "➕ <b>Add Required Group / Channel (Step 3/3)</b>\n\n"
        "Because this is a private invite link, send the group's numeric <b>Chat ID</b> "
        "(e.g. <code>-1001234567890</code>) so the bot can verify membership automatically.\n\n"
        "<i>Make sure this bot is promoted to Admin inside that group. Or type <code>skip</code> to add it later.</i>",
        reply_markup=back_to_groups_keyboard(),
    )


@router.message(AdminStates.waiting_group_chat_id)
async def handle_new_group_chat_id(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    raw = (message.text or "").strip()
    chat_id = None if raw.lower() in {"skip", "none", "-"} else normalize_chat_id(raw)
    if raw.lower() not in {"skip", "none", "-"} and chat_id is None:
        await message.answer(
            "⚠️ Invalid Chat ID. Send a numeric ID like <code>-1001234567890</code>, a <code>@username</code>, or <code>skip</code>."
        )
        return
    data = await state.get_data()
    grp = await db.add_required_group(
        title=str(data.get("new_group_title") or "Required Group"),
        invite_link=str(data.get("new_group_link") or ""),
        chat_id=chat_id,
    )
    await state.clear()
    await message.answer(
        f"✅ <b>Group Added!</b>\n\n{_build_group_detail_text(grp)}",
        reply_markup=group_detail_keyboard(grp),
        disable_web_page_preview=True,
    )


@router.callback_query(GroupAdminCallback.filter(F.action == "view"))
async def cb_group_view(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    grp = await db.get_required_group(callback_data.group_id)
    if grp is None:
        await callback.answer("Group not found.", show_alert=True)
        return
    if callback.message:
        await callback.message.edit_text(
            _build_group_detail_text(grp),
            reply_markup=group_detail_keyboard(grp),
            disable_web_page_preview=True,
        )
    await callback.answer()


@router.callback_query(GroupAdminCallback.filter(F.action == "toggle"))
async def cb_group_toggle(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    db: Database,
) -> None:
    grp = await db.get_required_group(callback_data.group_id)
    if grp is None:
        await callback.answer("Group not found.", show_alert=True)
        return
    updated = await db.update_required_group(grp.id, enabled=not grp.enabled)
    if updated and callback.message:
        await callback.message.edit_text(
            _build_group_detail_text(updated),
            reply_markup=group_detail_keyboard(updated),
            disable_web_page_preview=True,
        )
    await callback.answer(f"Group {'enabled' if updated and updated.enabled else 'disabled'}.")


@router.callback_query(GroupAdminCallback.filter(F.action == "test"))
async def cb_group_test(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    db: Database,
) -> None:
    grp = await db.get_required_group(callback_data.group_id)
    if grp is None:
        await callback.answer("Group not found.", show_alert=True)
        return
    ok, msg = await verify_bot_group_access(callback.bot, grp)
    await callback.answer(("✅ " if ok else "⚠️ ") + msg[:180], show_alert=True)


@router.callback_query(GroupAdminCallback.filter(F.action == "delete"))
async def cb_group_delete(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    db: Database,
) -> None:
    deleted = await db.delete_required_group(callback_data.group_id)
    text, groups, gate_enabled, req_count = await _render_groups_overview(db)
    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=groups_manager_keyboard(
                groups,
                force_join_enabled=gate_enabled,
                required_group_count=req_count,
            ),
            disable_web_page_preview=True,
        )
    await callback.answer("Group deleted." if deleted else "Group not found.")


@router.callback_query(GroupAdminCallback.filter(F.action == "edit_title"))
async def cb_group_edit_title_prompt(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    state: FSMContext,
) -> None:
    await state.update_data(edit_group_id=callback_data.group_id)
    await state.set_state(AdminStates.waiting_edit_group_title)
    if callback.message:
        await callback.message.edit_text(
            "✏️ <b>Edit Group Title</b>\n\nSend the new button title for this group.",
            reply_markup=back_to_groups_keyboard(),
        )
    await callback.answer()


@router.message(AdminStates.waiting_edit_group_title)
async def handle_edit_group_title(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    title = (message.text or "").strip()
    if not title:
        await message.answer("⚠️ Title cannot be empty.")
        return
    data = await state.get_data()
    grp_id = int(data.get("edit_group_id") or 0)
    await state.clear()
    updated = await db.update_required_group(grp_id, title=title)
    if not updated:
        await message.answer("⚠️ Group not found.", reply_markup=back_to_groups_keyboard())
        return
    await message.answer(
        f"✅ Title updated!\n\n{_build_group_detail_text(updated)}",
        reply_markup=group_detail_keyboard(updated),
        disable_web_page_preview=True,
    )


@router.callback_query(GroupAdminCallback.filter(F.action == "edit_link"))
async def cb_group_edit_link_prompt(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    state: FSMContext,
) -> None:
    await state.update_data(edit_group_id=callback_data.group_id)
    await state.set_state(AdminStates.waiting_edit_group_link)
    if callback.message:
        await callback.message.edit_text(
            "🔗 <b>Edit Group Invite Link</b>\n\nSend the new Telegram link (<code>https://t.me/...</code> or <code>@username</code>).",
            reply_markup=back_to_groups_keyboard(),
            disable_web_page_preview=True,
        )
    await callback.answer()


@router.message(AdminStates.waiting_edit_group_link)
async def handle_edit_group_link(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    link, auto_chat = normalize_telegram_link(message.text or "")
    if not link:
        await message.answer("⚠️ Please send a valid Telegram link (<code>https://t.me/...</code> or <code>@username</code>).")
        return
    data = await state.get_data()
    grp_id = int(data.get("edit_group_id") or 0)
    await state.clear()
    kwargs = {"invite_link": link}
    if auto_chat:
        kwargs["chat_id"] = auto_chat
    updated = await db.update_required_group(grp_id, **kwargs)
    if not updated:
        await message.answer("⚠️ Group not found.", reply_markup=back_to_groups_keyboard())
        return
    await message.answer(
        f"✅ Link updated!\n\n{_build_group_detail_text(updated)}",
        reply_markup=group_detail_keyboard(updated),
        disable_web_page_preview=True,
    )


@router.callback_query(GroupAdminCallback.filter(F.action == "edit_chat"))
async def cb_group_edit_chat_prompt(
    callback: CallbackQuery,
    callback_data: GroupAdminCallback,
    state: FSMContext,
) -> None:
    await state.update_data(edit_group_id=callback_data.group_id)
    await state.set_state(AdminStates.waiting_edit_group_chat)
    if callback.message:
        await callback.message.edit_text(
            "🆔 <b>Edit Group Chat ID</b>\n\n"
            "Send the group/channel <code>@username</code> or numeric ID (e.g. <code>-1001234567890</code>).\n"
            "Send <code>clear</code> to remove it.",
            reply_markup=back_to_groups_keyboard(),
        )
    await callback.answer()


@router.message(AdminStates.waiting_edit_group_chat)
async def handle_edit_group_chat(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    raw = (message.text or "").strip()
    if raw.lower() == "clear":
        new_chat = None
    else:
        new_chat = normalize_chat_id(raw)
        if new_chat is None:
            await message.answer("⚠️ Send a valid <code>@username</code>, numeric ID (<code>-100...</code>), or <code>clear</code>.")
            return
    data = await state.get_data()
    grp_id = int(data.get("edit_group_id") or 0)
    await state.clear()
    updated = await db.update_required_group(grp_id, chat_id=new_chat)
    if not updated:
        await message.answer("⚠️ Group not found.", reply_markup=back_to_groups_keyboard())
        return
    await message.answer(
        f"✅ Chat ID updated!\n\n{_build_group_detail_text(updated)}",
        reply_markup=group_detail_keyboard(updated),
        disable_web_page_preview=True,
    )


# ---------------------------------------------------------------------------
# Dynamic Bot Settings Admin Handlers
# ---------------------------------------------------------------------------


@router.callback_query(AdminCallback.filter(F.action == "settings"))
async def cb_bot_settings(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    config: BotConfig,
) -> None:
    await state.clear()
    settings = await db.get_bot_settings(config)
    if callback.message:
        try:
            await callback.message.edit_text(
                _build_settings_overview_text(settings),
                reply_markup=bot_settings_keyboard(settings),
            )
        except Exception:
            await callback.message.answer(
                _build_settings_overview_text(settings),
                reply_markup=bot_settings_keyboard(settings),
            )
    await callback.answer()


@router.callback_query(SettingAdminCallback.filter())
async def cb_edit_setting_prompt(
    callback: CallbackQuery,
    callback_data: SettingAdminCallback,
    state: FSMContext,
    db: Database,
    config: BotConfig,
) -> None:
    key = callback_data.key
    if key not in SETTING_LABELS:
        await callback.answer("Unknown setting.", show_alert=True)
        return
    label, hint = SETTING_LABELS[key]
    settings = await db.get_bot_settings(config)
    current_val = getattr(settings, key, "")
    await state.update_data(edit_setting_key=key)
    await state.set_state(AdminStates.waiting_setting_value)
    if callback.message:
        await callback.message.edit_text(
            f"✏️ <b>Edit {label}</b>\n\n"
            f"<b>Current value:</b>\n<i>{escape_html(str(current_val)[:600])}</i>\n\n"
            f"{hint}\n\nSend /cancel to abort.",
            reply_markup=back_to_settings_keyboard(),
        )
    await callback.answer()


@router.message(AdminStates.waiting_setting_value)
async def handle_setting_value_input(
    message: Message,
    state: FSMContext,
    db: Database,
    config: BotConfig,
) -> None:
    data = await state.get_data()
    key = str(data.get("edit_setting_key") or "")
    if key not in SETTING_LABELS:
        await state.clear()
        await message.answer("⚠️ Setting session expired.", reply_markup=back_to_settings_keyboard())
        return
    value = (message.text or "").strip()
    if not value:
        await message.answer("⚠️ Value cannot be empty.")
        return
    max_len = 1500 if key in {"welcome_message", "force_join_message"} else 120
    await db.set_setting(key, value[:max_len])
    await state.clear()
    settings = await db.get_bot_settings(config)
    label, _ = SETTING_LABELS[key]
    await message.answer(
        f"✅ <b>{label} updated!</b>\n\n" + _build_settings_overview_text(settings),
        reply_markup=bot_settings_keyboard(settings),
    )


# ---------------------------------------------------------------------------
# Existing Admin Analytics, Users, Ban/Unban & Broadcast Handlers
# ---------------------------------------------------------------------------


@router.callback_query(AdminCallback.filter(F.action == "recent_downloads"))
async def cb_recent_downloads(callback: CallbackQuery, db: Database) -> None:
    rows = await db.get_recent_downloads(limit=10)
    if not rows:
        text = "📈 <b>Recent Downloads</b>\n\nNo downloads recorded yet."
    else:
        lines = ["📈 <b>Last 10 Downloads</b>\n"]
        for row in rows:
            uname = f"@{row['username']}" if row.get("username") else f"ID:{row['user_id']}"
            status_icon = "✅" if row["status"] == "success" else ("🛑" if row["status"] == "cancelled" else "❌")
            size_str = format_bytes(row["file_size_bytes"])
            lines.append(
                f"{status_icon} <b>{row['platform'].upper()}</b> [{escape_html(row['quality'])}] "
                f"· <code>{size_str}</code> · {escape_html(uname)}\n"
                f"   <i>{escape_html(str(row['title'])[:48])}</i>"
            )
        text = "\n".join(lines)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(AdminCallback.filter(F.action == "users"))
async def cb_recent_users(callback: CallbackQuery, db: Database) -> None:
    users = await db.get_recent_users(limit=15)
    if not users:
        text = "👥 <b>Users</b>\n\nNo users registered yet."
    else:
        lines = ["👥 <b>Recently Active Users (Top 15)</b>\n"]
        for u in users:
            handle = f"@{u.username}" if u.username else "no-username"
            status_flag = "🚫 BANNED" if u.is_banned else "🟢"
            lines.append(
                f"{status_flag} <code>{u.user_id}</code> · {escape_html(u.full_name[:28])} ({escape_html(handle)})"
            )
        lines.append("\n<i>Use Ban / Unban buttons or /ban &lt;id&gt; and /unban &lt;id&gt;.</i>")
        text = "\n".join(lines)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(AdminCallback.filter(F.action == "ban"))
async def cb_ban_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_ban_user_id)
    if callback.message:
        await callback.message.edit_text(
            "🚫 <b>Ban User</b>\n\nSend the numeric Telegram User ID to ban (optionally followed by a reason):\n"
            "<code>123456789 Spamming links</code>",
            reply_markup=back_to_admin_keyboard(),
        )
    await callback.answer()


@router.message(AdminStates.waiting_ban_user_id)
async def handle_ban_input(
    message: Message,
    state: FSMContext,
    db: Database,
    config: BotConfig,
) -> None:
    parts = (message.text or "").strip().split(maxsplit=1)
    if not parts or not parts[0].lstrip("-").isdigit():
        await message.answer("⚠️ Please send a valid numeric Telegram User ID (e.g. <code>123456789</code>).")
        return
    target_id = int(parts[0])
    if target_id in config.admin_ids:
        await message.answer("⚠️ Cannot ban an administrator.")
        return
    reason = parts[1].strip() if len(parts) > 1 else "Banned by administrator"
    await db.set_user_ban(target_id, True, reason=reason)
    await state.clear()
    await message.answer(
        f"🚫 User <code>{target_id}</code> has been banned.\nReason: <i>{escape_html(reason)}</i>",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(AdminCallback.filter(F.action == "unban"))
async def cb_unban_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_unban_user_id)
    if callback.message:
        await callback.message.edit_text(
            "✅ <b>Unban User</b>\n\nSend the numeric Telegram User ID to unban:\n<code>123456789</code>",
            reply_markup=back_to_admin_keyboard(),
        )
    await callback.answer()


@router.message(AdminStates.waiting_unban_user_id)
async def handle_unban_input(message: Message, state: FSMContext, db: Database) -> None:
    raw = (message.text or "").strip()
    if not raw.lstrip("-").isdigit():
        await message.answer("⚠️ Please send a valid numeric Telegram User ID.")
        return
    target_id = int(raw)
    await db.set_user_ban(target_id, False, reason=None)
    await state.clear()
    await message.answer(
        f"✅ User <code>{target_id}</code> has been unbanned.",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(AdminCallback.filter(F.action == "broadcast"))
async def cb_broadcast_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_broadcast_message)
    if callback.message:
        await callback.message.edit_text(
            "📢 <b>Broadcast Composer</b>\n\n"
            "Send the message (text, photo, or video) you wish to broadcast to all active users.\n"
            "Send /cancel to abort.",
            reply_markup=back_to_admin_keyboard(),
        )
    await callback.answer()


@router.message(AdminStates.waiting_broadcast_message)
async def handle_broadcast_preview(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    recipients = await db.get_broadcast_user_ids()
    await state.update_data(
        broadcast_chat_id=message.chat.id,
        broadcast_message_id=message.message_id,
    )
    await state.set_state(AdminStates.waiting_broadcast_confirm)
    await message.answer(
        f"📢 <b>Confirm Broadcast</b>\n\n"
        f"Your message above is ready to be copied to <b>{len(recipients)}</b> active non-banned users.\n"
        "Proceed?",
        reply_markup=broadcast_confirm_keyboard(),
    )


@router.callback_query(
    AdminStates.waiting_broadcast_confirm,
    AdminCallback.filter(F.action == "broadcast_cancel"),
)
async def cb_broadcast_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            "❌ Broadcast cancelled.",
            reply_markup=back_to_admin_keyboard(),
        )
    await callback.answer()


@router.callback_query(
    AdminStates.waiting_broadcast_confirm,
    AdminCallback.filter(F.action == "broadcast_confirm"),
)
async def cb_broadcast_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
) -> None:
    data = await state.get_data()
    source_chat_id = data.get("broadcast_chat_id")
    source_message_id = data.get("broadcast_message_id")
    await state.clear()

    if not source_chat_id or not source_message_id or not callback.message:
        await callback.answer("Broadcast session expired.", show_alert=True)
        return

    user_ids = await db.get_broadcast_user_ids()
    await callback.answer("Broadcast started...")
    progress_msg = await callback.message.edit_text(
        f"📢 <b>Broadcasting to {len(user_ids)} users...</b>"
    )

    sent = 0
    failed = 0
    for idx, uid in enumerate(user_ids, start=1):
        try:
            await callback.bot.copy_message(
                chat_id=uid,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            )
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 0.5)
            try:
                await callback.bot.copy_message(
                    chat_id=uid,
                    from_chat_id=source_chat_id,
                    message_id=source_message_id,
                )
                sent += 1
            except Exception:
                failed += 1
        except TelegramForbiddenError:
            failed += 1
        except Exception as exc:
            logger.debug("Broadcast delivery failed for %s: %s", uid, exc)
            failed += 1

        if idx % 25 == 0:
            try:
                await progress_msg.edit_text(
                    f"📢 <b>Broadcasting...</b> ({idx}/{len(user_ids)})\n"
                    f"✅ Delivered: <code>{sent}</code> | ❌ Failed/Blocked: <code>{failed}</code>"
                )
            except Exception:
                pass
        await asyncio.sleep(0.04)

    await progress_msg.edit_text(
        "📢 <b>Broadcast Complete</b>\n\n"
        f"• Total Recipients: <code>{len(user_ids)}</code>\n"
        f"• Delivered: <code>{sent}</code>\n"
        f"• Failed / Blocked Bot: <code>{failed}</code>",
        reply_markup=back_to_admin_keyboard(),
    )
