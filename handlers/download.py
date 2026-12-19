"""URL detection, metadata preview, quality selection, and download execution handlers."""

from __future__ import annotations

import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from aiogram.utils.chat_action import ChatActionSender

from config import BotConfig
from database.db import Database
from keyboards.inline import (
    DownloadCallback,
    active_job_keyboard,
    main_menu_keyboard,
    quality_selection_keyboard,
)
from services.downloader import (
    DownloadCancelledError,
    DownloadError,
    DownloadProgress,
    DownloadTimeoutError,
    FileTooLargeError,
    MediaDownloader,
    MediaInfo,
    MediaUnavailableError,
)
from services.queue_manager import QueueFullError, QueueManager
from utils.cleanup import cleanup_job_directory
from utils.formatters import (
    escape_html,
    format_bytes,
    format_duration,
    render_progress_bar,
)
from utils.rate_limiter import RateLimiter
from utils.validators import Platform, detect_supported_url

logger = logging.getLogger(__name__)

router = Router(name="download_workflow")


def _format_platform_badge(info: MediaInfo) -> str:
    if info.platform == Platform.TIKTOK:
        return "🎵 TikTok"
    if info.is_short:
        return "📱 YouTube Shorts"
    return "▶️ YouTube"


def _build_preview_caption(info: MediaInfo, max_size_mb: int) -> str:
    return (
        f"<b>{_format_platform_badge(info)} Detected</b>\n\n"
        f"🎬 <b>Title:</b> {escape_html(info.title[:160])}\n"
        f"👤 <b>Creator:</b> {escape_html(info.uploader[:80])}\n"
        f"⏱ <b>Duration:</b> <code>{format_duration(info.duration)}</code>\n\n"
        f"Select a download option below <i>(max {max_size_mb} MB)</i>:"
    )


@router.message(F.text & ~F.text.startswith("/"))
async def handle_url_message(
    message: Message,
    state: FSMContext,
    config: BotConfig,
    downloader: MediaDownloader,
    queue_manager: QueueManager,
    rate_limiter: RateLimiter,
    is_admin: bool = False,
) -> None:
    if not message.from_user or not message.text:
        return

    user_id = message.from_user.id
    detected = detect_supported_url(message.text)

    if detected is None:
        current_state = await state.get_state()
        if current_state is not None or "http" in message.text.lower():
            await message.answer(
                "⚠️ <b>Unsupported or Invalid URL</b>\n\n"
                "Please send a valid, public <b>TikTok</b> or <b>YouTube / Shorts</b> link.\n"
                "<i>Example: https://www.tiktok.com/... or https://youtu.be/...</i>",
                reply_markup=main_menu_keyboard(is_admin=is_admin),
            )
        else:
            await message.answer(
                "👋 Send a public <b>TikTok</b> or <b>YouTube</b> link to download, "
                "or choose an option from the menu below.",
                reply_markup=main_menu_keyboard(is_admin=is_admin),
            )
        return

    if await queue_manager.has_active_job(user_id):
        await message.answer(
            "⏳ You already have a download in progress. Wait for it to finish or send /cancel."
        )
        return

    wait_seconds = await rate_limiter.check_and_consume(user_id, bypass=is_admin)
    if wait_seconds > 0:
        await message.answer(
            f"🚦 Please wait <b>{wait_seconds:.0f}s</b> before starting another request."
        )
        return

    await state.clear()
    status_msg = await message.answer(
        f"🔍 <b>Analyzing {_format_platform_badge(MediaInfo(url=detected.url, platform=detected.platform, is_short=detected.is_short, title='', uploader='', duration=None, thumbnail_url=None, options=()))} link...</b>\n"
        "Fetching title, thumbnail, duration, and available formats."
    )

    try:
        async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
            media_info = await downloader.fetch_media_info(detected)
    except MediaUnavailableError as exc:
        await status_msg.edit_text(f"🚫 <b>Media Unavailable</b>\n\n{escape_html(str(exc))}")
        return
    except DownloadError as exc:
        await status_msg.edit_text(f"❌ <b>Extraction Failed</b>\n\n{escape_html(str(exc))}")
        return
    except Exception:
        logger.exception("Unexpected error during metadata fetch")
        await status_msg.edit_text(
            "❌ <b>Unexpected Error</b>\n\nUnable to read this link right now. Please try again."
        )
        return

    token = await queue_manager.store_selection(user_id, media_info)
    caption = _build_preview_caption(media_info, config.max_file_size_mb)
    keyboard = quality_selection_keyboard(
        token,
        media_info.options,
        max_file_size_bytes=config.max_file_size_bytes,
    )

    if media_info.thumbnail_url:
        try:
            await message.answer_photo(
                photo=media_info.thumbnail_url,
                caption=caption,
                reply_markup=keyboard,
            )
            await status_msg.delete()
            return
        except Exception:
            logger.debug("Falling back to text preview (thumbnail fetch failed)")

    await status_msg.edit_text(caption, reply_markup=keyboard, disable_web_page_preview=True)


@router.callback_query(DownloadCallback.filter())
async def handle_quality_choice(
    callback: CallbackQuery,
    callback_data: DownloadCallback,
    config: BotConfig,
    db: Database,
    downloader: MediaDownloader,
    queue_manager: QueueManager,
) -> None:
    msg = callback.message
    user_id = callback.from_user.id
    if msg is None:
        await callback.answer("Original message is no longer accessible.", show_alert=True)
        return

    if callback_data.quality == "cancel":
        await queue_manager.remove_selection(callback_data.token)
        if msg is not None:
            if msg.photo:
                await msg.edit_caption(caption="❌ Download cancelled.")
            else:
                await msg.edit_text("❌ Download cancelled.")
        await callback.answer("Cancelled.")
        return

    selection = await queue_manager.get_selection(callback_data.token, user_id)
    if selection is None:
        await callback.answer(
            "This selection has expired. Please send the link again.",
            show_alert=True,
        )
        return

    selected_opt = next(
        (opt for opt in selection.media_info.options if opt.key == callback_data.quality),
        None,
    )
    if selected_opt is None:
        await callback.answer("Invalid quality option selected.", show_alert=True)
        return

    if (
        selected_opt.estimated_bytes
        and selected_opt.estimated_bytes > config.max_file_size_bytes * 1.15
    ):
        await callback.answer(
            f"Estimated size (~{format_bytes(selected_opt.estimated_bytes)}) exceeds Telegram's {config.max_file_size_mb} MB limit. Pick a lower quality or MP3.",
            show_alert=True,
        )
        return

    try:
        job = await queue_manager.register_job(
            user_id=user_id,
            url=selection.media_info.url,
            quality_key=selected_opt.key,
        )
    except QueueFullError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    await queue_manager.remove_selection(callback_data.token)
    await callback.answer("Starting download...")

    if msg is not None:
        try:
            await msg.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

    status_msg = await msg.answer(
        f"⏳ <b>Queued</b>\n"
        f"🎬 {escape_html(selection.media_info.title[:100])}\n"
        f"📦 Format: <b>{escape_html(selected_opt.label)}</b>",
        reply_markup=active_job_keyboard(),
    )

    current_task = asyncio.current_task()
    job.task = current_task

    downloaded_file = None
    last_edit_ts = 0.0
    edit_lock = asyncio.Lock()

    async def safe_edit_status(text: str, *, with_cancel: bool = True) -> None:
        async with edit_lock:
            try:
                await status_msg.edit_text(
                    text,
                    reply_markup=active_job_keyboard() if with_cancel else None,
                )
            except Exception:
                pass

    async def on_progress(progress: DownloadProgress) -> None:
        nonlocal last_edit_ts
        now = time.monotonic()
        if progress.stage == "downloading" and (now - last_edit_ts) < 1.8 and progress.percent < 99.0:
            return
        last_edit_ts = now

        if progress.stage == "processing":
            await safe_edit_status(
                f"⚙️ <b>Processing with FFmpeg...</b>\n\n"
                f"🎬 {escape_html(selection.media_info.title[:90])}\n"
                f"📦 Format: <b>{escape_html(selected_opt.label)}</b>"
            )
            return

        bar = render_progress_bar(progress.percent)
        size_line = (
            f"{format_bytes(progress.downloaded_bytes)} / {format_bytes(progress.total_bytes)}"
            if progress.total_bytes > 0
            else format_bytes(progress.downloaded_bytes)
        )
        speed_line = f" · {format_bytes(progress.speed_bytes)}/s" if progress.speed_bytes > 0 else ""
        eta_line = f" · ETA {progress.eta_seconds}s" if progress.eta_seconds else ""
        await safe_edit_status(
            f"⬇️ <b>Downloading Media</b>\n\n"
            f"<code>{bar}</code>\n"
            f"💾 <code>{size_line}{speed_line}{eta_line}</code>\n"
            f"📦 Format: <b>{escape_html(selected_opt.label)}</b>"
        )

    media_info = selection.media_info
    content_type = "audio" if selected_opt.is_audio else ("shorts" if media_info.is_short else "video")

    waiting_decremented = False
    try:
        queue_manager.increment_waiting()
        if queue_manager.semaphore.locked():
            await safe_edit_status(
                f"🚦 <b>In Download Queue</b> (Waiting: {queue_manager.waiting_count})\n\n"
                f"🎬 {escape_html(media_info.title[:90])}\n"
                "Your download will begin automatically as soon as a slot opens."
            )

        async with queue_manager.semaphore:
            queue_manager.decrement_waiting()
            waiting_decremented = True
            if job.cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            job.status = "downloading"
            await safe_edit_status(
                f"⬇️ <b>Starting Download...</b>\n\n"
                f"🎬 {escape_html(media_info.title[:90])}\n"
                f"📦 Format: <b>{escape_html(selected_opt.label)}</b>"
            )

            downloaded_file = await downloader.download_media(
                user_id=user_id,
                media_info=media_info,
                quality_key=selected_opt.key,
                cancel_event=job.cancel_event,
                on_progress=on_progress,
            )

            job.status = "uploading"
            await safe_edit_status(
                f"📤 <b>Uploading to Telegram...</b>\n\n"
                f"🎬 {escape_html(downloaded_file.title[:90])}\n"
                f"💾 Size: <code>{format_bytes(downloaded_file.file_size)}</code>",
                with_cancel=False,
            )

            bot_settings = await db.get_bot_settings(config)
            caption = (
                f"🎬 <b>{escape_html(downloaded_file.title[:160])}</b>\n"
                f"📦 {escape_html(downloaded_file.quality_label)} · "
                f"💾 {format_bytes(downloaded_file.file_size)}\n\n"
                f"⚡ Downloaded via <b>{escape_html(bot_settings.bot_name)}</b>"
            )

            thumb_input = (
                FSInputFile(downloaded_file.thumbnail_path)
                if downloaded_file.thumbnail_path and downloaded_file.thumbnail_path.exists()
                else None
            )
            media_input = FSInputFile(downloaded_file.file_path)

            if downloaded_file.is_audio:
                async with ChatActionSender.upload_document(bot=msg.bot, chat_id=msg.chat.id):
                    await msg.answer_audio(
                        audio=media_input,
                        title=downloaded_file.title[:64],
                        performer=downloaded_file.uploader[:64],
                        duration=downloaded_file.duration,
                        thumbnail=thumb_input,
                        caption=caption,
                    )
            else:
                async with ChatActionSender.upload_video(bot=msg.bot, chat_id=msg.chat.id):
                    await msg.answer_video(
                        video=media_input,
                        duration=downloaded_file.duration,
                        width=downloaded_file.width,
                        height=downloaded_file.height,
                        thumbnail=thumb_input,
                        caption=caption,
                        supports_streaming=True,
                    )

            await db.log_download(
                user_id=user_id,
                platform=downloaded_file.platform.value,
                content_type=downloaded_file.content_type,
                quality=selected_opt.key,
                title=downloaded_file.title,
                url=media_info.url,
                file_size_bytes=downloaded_file.file_size,
                status="success",
            )
            try:
                await status_msg.delete()
            except Exception:
                pass

    except DownloadCancelledError:
        await db.log_download(
            user_id=user_id,
            platform=media_info.platform.value,
            content_type=content_type,
            quality=selected_opt.key,
            title=media_info.title,
            url=media_info.url,
            file_size_bytes=0,
            status="cancelled",
            error_message="Cancelled by user",
        )
        await safe_edit_status("🛑 <b>Download Cancelled.</b>", with_cancel=False)
    except FileTooLargeError as exc:
        await db.log_download(
            user_id=user_id,
            platform=media_info.platform.value,
            content_type=content_type,
            quality=selected_opt.key,
            title=media_info.title,
            url=media_info.url,
            file_size_bytes=exc.size_bytes,
            status="failed",
            error_message=str(exc),
        )
        await safe_edit_status(f"⚠️ <b>File Too Large</b>\n\n{escape_html(str(exc))}", with_cancel=False)
    except (MediaUnavailableError, DownloadTimeoutError, DownloadError) as exc:
        await db.log_download(
            user_id=user_id,
            platform=media_info.platform.value,
            content_type=content_type,
            quality=selected_opt.key,
            title=media_info.title,
            url=media_info.url,
            file_size_bytes=0,
            status="failed",
            error_message=str(exc),
        )
        await safe_edit_status(f"❌ <b>Download Failed</b>\n\n{escape_html(str(exc))}", with_cancel=False)
    except Exception as exc:
        logger.exception("Unhandled error during download delivery for user %s", user_id)
        await db.log_download(
            user_id=user_id,
            platform=media_info.platform.value,
            content_type=content_type,
            quality=selected_opt.key,
            title=media_info.title,
            url=media_info.url,
            file_size_bytes=0,
            status="failed",
            error_message=str(exc),
        )
        await safe_edit_status(
            "❌ <b>Upload Error</b>\n\nSomething went wrong while delivering your file. Please try again.",
            with_cancel=False,
        )
    finally:
        if not waiting_decremented:
            queue_manager.decrement_waiting()
        if downloaded_file is not None:
            cleanup_job_directory(downloaded_file.job_dir)
        await queue_manager.unregister_job(job)
