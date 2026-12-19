"""Core command handlers: /start, /help, /stats, /cancel, and force-join verification."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import BotConfig
from database.db import BotSettings, Database
from keyboards.inline import (
    ForceJoinCallback,
    back_to_menu_keyboard,
    force_join_keyboard,
    main_menu_keyboard,
)
from services.force_join import build_force_join_text, check_user_membership
from services.queue_manager import QueueManager
from utils.formatters import escape_html, format_bytes

router = Router(name="start_commands")

WELCOME_TEXT = (
    "👋 Welcome to SA DARK DOWNLOADER!\n\n"
    "🎬 Download TikTok & YouTube videos easily.\n"
    "⚡ Fast processing\n"
    "🔥 High-quality downloads\n"
    "💎 Easy to use"
)


def build_help_text(config: BotConfig, bot_settings: BotSettings | None = None) -> str:
    bot_name = bot_settings.bot_name if bot_settings else config.bot_name
    support = bot_settings.support_contact if bot_settings else config.support_contact
    return (
        f"ℹ️ <b>{escape_html(bot_name)} — Help &amp; Guide</b>\n\n"
        "<b>Supported Platforms</b>\n"
        "• <b>TikTok</b> — Videos without watermark, with watermark, or MP3 audio\n"
        "• <b>YouTube &amp; Shorts</b> — 360p, 480p, 720p, 1080p MP4, or 192kbps MP3\n\n"
        "<b>How to Download</b>\n"
        "1. Paste and send any public TikTok or YouTube link directly in chat.\n"
        "2. Review the video title, duration, and available options.\n"
        "3. Tap your preferred quality or MP3 format.\n"
        "4. Receive your media directly in Telegram.\n\n"
        "<b>Commands</b>\n"
        "• /start — Open the main menu\n"
        "• /help — Show this guide\n"
        "• /stats — View your personal download statistics\n"
        "• /cancel — Cancel an active download or prompt\n\n"
        f"<b>Upload Limit:</b> {config.max_file_size_mb} MB per file via Telegram Bot API.\n"
        f"<b>Support:</b> {escape_html(support)}\n\n"
        "<i>Note: Only publicly accessible videos are supported. Please respect creator copyrights and platform terms.</i>"
    )


async def build_user_stats_text(db: Database, user_id: int) -> str:
    stats = await db.get_user_stats(user_id)
    if stats is None:
        return "📊 No statistics recorded yet. Send a TikTok or YouTube link to start!"
    return (
        "📊 <b>Your Download Statistics</b>\n\n"
        f"• <b>Total Downloads:</b> <code>{stats.total_downloads}</code>\n"
        f"• <b>TikTok Videos:</b> <code>{stats.tiktok_downloads}</code>\n"
        f"• <b>YouTube Videos &amp; Shorts:</b> <code>{stats.youtube_downloads}</code>\n"
        f"• <b>MP3 Audio Extractions:</b> <code>{stats.mp3_downloads}</code>\n"
        f"• <b>Total Data Delivered:</b> <code>{format_bytes(stats.total_bytes)}</code>\n\n"
        f"🗓 <b>Joined:</b> <code>{escape_html(stats.joined_at)} UTC</code>\n"
        f"🕒 <b>Last Active:</b> <code>{escape_html(stats.last_active)} UTC</code>"
    )


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    db: Database,
    config: BotConfig,
    bot_settings: BotSettings | None = None,
    is_admin: bool = False,
) -> None:
    await state.clear()
    settings = bot_settings or await db.get_bot_settings(config)
    await message.answer(
        settings.welcome_message,
        reply_markup=main_menu_keyboard(is_admin=is_admin),
        parse_mode=None,
    )


@router.callback_query(ForceJoinCallback.filter(F.action == "verify"))
async def cb_verify_force_join(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    config: BotConfig,
    is_admin: bool = False,
) -> None:
    check = await check_user_membership(callback.bot, db, callback.from_user.id, config)
    if is_admin or check.unlocked:
        await state.clear()
        await callback.answer("✅ Unlocked! Welcome!", show_alert=False)
        if callback.message is not None:
            try:
                await callback.message.edit_text(
                    check.settings.welcome_message,
                    reply_markup=main_menu_keyboard(is_admin=is_admin),
                    parse_mode=None,
                )
            except Exception:
                await callback.message.answer(
                    check.settings.welcome_message,
                    reply_markup=main_menu_keyboard(is_admin=is_admin),
                    parse_mode=None,
                )
        return

    await callback.answer(
        f"❌ Not verified yet! Joined {check.joined_count}/{check.required_count} required group(s). Please join the missing group(s) and tap Verify again.",
        show_alert=True,
    )
    if callback.message is not None:
        try:
            await callback.message.edit_text(
                build_force_join_text(check),
                reply_markup=force_join_keyboard(check),
            )
        except Exception:
            pass


@router.message(Command("help"))
async def cmd_help(
    message: Message,
    config: BotConfig,
    db: Database,
    bot_settings: BotSettings | None = None,
) -> None:
    settings = bot_settings or await db.get_bot_settings(config)
    await message.answer(
        build_help_text(config, settings),
        reply_markup=back_to_menu_keyboard(),
        disable_web_page_preview=True,
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    text = await build_user_stats_text(db, message.from_user.id)
    await message.answer(text, reply_markup=back_to_menu_keyboard())


@router.message(Command("cancel"))
async def cmd_cancel(
    message: Message,
    state: FSMContext,
    queue_manager: QueueManager,
    is_admin: bool = False,
) -> None:
    current_state = await state.get_state()
    await state.clear()
    cancelled_jobs = 0
    if message.from_user:
        cancelled_jobs = await queue_manager.cancel_user_jobs(message.from_user.id)

    if cancelled_jobs > 0:
        await message.answer(
            "🛑 <b>Download Cancelled</b>\n\nYour active download has been stopped and temporary files cleared.",
            reply_markup=main_menu_keyboard(is_admin=is_admin),
        )
    elif current_state is not None:
        await message.answer(
            "❌ <b>Action Cancelled</b>\n\nReturned to the main menu.",
            reply_markup=main_menu_keyboard(is_admin=is_admin),
        )
    else:
        await message.answer(
            "ℹ️ There is no active download to cancel. Send any TikTok or YouTube link anytime!",
            reply_markup=main_menu_keyboard(is_admin=is_admin),
        )


@router.message(Command("admin"))
async def cmd_admin_denied(message: Message) -> None:
    """Explicitly deny /admin for anyone whose Telegram ID is not authorized."""
    await message.answer("⛔ <b>Access Denied</b>\n\nThe <code>/admin</code> panel is restricted to the authorized bot owner only.")
