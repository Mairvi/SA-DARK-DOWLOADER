"""Application entrypoint for SAHIL OFFICIAL DOWNLOADER Telegram Bot."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from config import load_config
from database.db import Database
from handlers import (
    UserContextMiddleware,
    admin_router,
    callbacks_router,
    download_router,
    start_router,
)
from services.downloader import MediaDownloader
from services.queue_manager import QueueManager
from utils.cleanup import cleanup_stale_temp_dirs
from utils.logger import setup_logging
from utils.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)


async def _periodic_temp_cleanup(temp_dir, max_age_minutes: int) -> None:
    while True:
        await asyncio.sleep(600)
        cleanup_stale_temp_dirs(temp_dir, max_age_minutes=max_age_minutes)


async def _register_bot_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="Start bot & open main menu"),
        BotCommand(command="help", description="Help & supported formats"),
        BotCommand(command="stats", description="View your download statistics"),
        BotCommand(command="cancel", description="Cancel active download"),
    ]
    await bot.set_my_commands(commands)


async def main() -> None:
    config = load_config(require_token=True)
    setup_logging(config.log_level)
    logger.info("Starting %s...", config.bot_name)

    cleanup_stale_temp_dirs(
        config.temp_dir,
        max_age_minutes=config.temp_cleanup_max_age_minutes,
    )

    db = Database(config.database_path)
    await db.connect()

    downloader = MediaDownloader(config)
    queue_manager = QueueManager(
        max_concurrent_downloads=config.max_concurrent_downloads,
        max_active_per_user=config.max_active_per_user,
    )
    rate_limiter = RateLimiter(cooldown_seconds=config.rate_limit_seconds)

    bot_kwargs = {
        "token": config.bot_token,
        "default": DefaultBotProperties(parse_mode=ParseMode.HTML),
    }
    if config.telegram_local_api_url:
        api_server = TelegramAPIServer.from_base(config.telegram_local_api_url)
        bot_kwargs["session"] = AiohttpSession(api=api_server)
        logger.info("Using custom Telegram Local Bot API server: %s", config.telegram_local_api_url)

    bot = Bot(**bot_kwargs)

    dp = Dispatcher(storage=MemoryStorage())

    # Register global middleware for user tracking, ban checks, and maintenance mode
    context_mw = UserContextMiddleware(db=db, config=config)
    dp.message.outer_middleware(context_mw)
    dp.callback_query.outer_middleware(context_mw)

    # Router registration order matters: admin & start commands before catch-all URL handler
    dp.include_router(admin_router)
    dp.include_router(start_router)
    dp.include_router(callbacks_router)
    dp.include_router(download_router)

    cleanup_task = asyncio.create_task(
        _periodic_temp_cleanup(
            config.temp_dir,
            max_age_minutes=config.temp_cleanup_max_age_minutes,
        )
    )

    try:
        await _register_bot_commands(bot)
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Bot polling started successfully.")
        await dp.start_polling(
            bot,
            config=config,
            db=db,
            downloader=downloader,
            queue_manager=queue_manager,
            rate_limiter=rate_limiter,
        )
    finally:
        cleanup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cleanup_task
        await db.close()
        await bot.session.close()
        logger.info("%s shut down cleanly.", config.bot_name)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
