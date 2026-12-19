"""Inline menu callback handlers and active download cancellation button."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery

from config import BotConfig
from database.db import BotSettings, Database
from handlers.start import build_help_text, build_user_stats_text
from keyboards.inline import (
    ActiveJobCallback,
    MenuCallback,
    back_to_menu_keyboard,
    main_menu_keyboard,
)
from services.queue_manager import QueueManager
from utils.formatters import escape_html

router = Router(name="menu_callbacks")


class DownloadStates(StatesGroup):
    waiting_for_url = State()


async def _edit_or_send(callback: CallbackQuery, text: str, reply_markup, *, parse_mode: str | None = "HTML") -> None:
    msg = callback.message
    if msg is None:
        await callback.answer()
        return
    try:
        if msg.text is not None:
            await msg.edit_text(
                text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
        else:
            await msg.answer(
                text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
    except Exception:
        await msg.answer(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=True,
        )


@router.callback_query(MenuCallback.filter(F.action == "home"))
async def cb_home(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    config: BotConfig,
    bot_settings: BotSettings | None = None,
    is_admin: bool = False,
) -> None:
    await state.clear()
    settings = bot_settings or await db.get_bot_settings(config)
    await _edit_or_send(
        callback,
        settings.welcome_message,
        main_menu_keyboard(is_admin=is_admin),
        parse_mode=None,
    )
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "tiktok"))
async def cb_tiktok(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(DownloadStates.waiting_for_url)
    await _edit_or_send(
        callback,
        (
            "🎵 <b>TikTok Downloader</b>\n\n"
            "Send any public TikTok video link below.\n\n"
            "<b>Available formats:</b>\n"
            "• 💧 Without Watermark (HD)\n"
            "• 🏷️ With Watermark\n"
            "• 🎧 Audio MP3\n\n"
            "<i>Example: https://www.tiktok.com/@creator/video/1234567890</i>"
        ),
        back_to_menu_keyboard(),
    )
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "youtube"))
async def cb_youtube(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(DownloadStates.waiting_for_url)
    await _edit_or_send(
        callback,
        (
            "▶️ <b>YouTube &amp; Shorts Downloader</b>\n\n"
            "Send any public YouTube video or YouTube Shorts link below.\n\n"
            "<b>Available formats:</b>\n"
            "• 🎬 360p, 480p, 720p, 1080p MP4 (when available)\n"
            "• 🎧 Audio MP3 (192kbps)\n\n"
            "<i>Example: https://youtu.be/dQw4w9WgXcQ</i>"
        ),
        back_to_menu_keyboard(),
    )
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "stats"))
async def cb_stats(callback: CallbackQuery, db: Database) -> None:
    text = await build_user_stats_text(db, callback.from_user.id)
    await _edit_or_send(callback, text, back_to_menu_keyboard())
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "help"))
async def cb_help(
    callback: CallbackQuery,
    config: BotConfig,
    db: Database,
    bot_settings: BotSettings | None = None,
) -> None:
    settings = bot_settings or await db.get_bot_settings(config)
    await _edit_or_send(callback, build_help_text(config, settings), back_to_menu_keyboard())
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "developer"))
async def cb_developer(
    callback: CallbackQuery,
    config: BotConfig,
    db: Database,
    bot_settings: BotSettings | None = None,
) -> None:
    settings = bot_settings or await db.get_bot_settings(config)
    text = (
        "👨‍💻 <b>Developer Information</b>\n\n"
        f"• <b>Bot Name:</b> {escape_html(settings.bot_name)}\n"
        f"• <b>Developer:</b> {escape_html(settings.developer_username)}\n"
        f"• <b>Support:</b> {escape_html(settings.support_contact)}\n\n"
        "<b>Core Architecture</b>\n"
        "• Python 3.11+ &amp; aiogram 3.x (Async)\n"
        "• yt-dlp + FFmpeg media pipeline\n"
        "• SQLite (aiosqlite WAL) persistence\n"
        "• Automatic queue &amp; temp file cleanup"
    )
    await _edit_or_send(callback, text, back_to_menu_keyboard())
    await callback.answer()


@router.callback_query(ActiveJobCallback.filter(F.action == "cancel"))
async def cb_cancel_active_job(
    callback: CallbackQuery,
    queue_manager: QueueManager,
) -> None:
    cancelled = await queue_manager.cancel_user_jobs(callback.from_user.id)
    if cancelled > 0:
        await callback.answer("Cancelling active download...", show_alert=False)
    else:
        await callback.answer("No active download running.", show_alert=False)
