"""Application entrypoint for SA DARK DOWNLOADER Telegram Bot."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
import time

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramConflictError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent
from aiohttp import web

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
_STARTED_AT = time.monotonic()


async def _periodic_temp_cleanup(temp_dir, max_age_minutes: int) -> None:
    while True:
        try:
            await asyncio.sleep(600)
            cleanup_stale_temp_dirs(temp_dir, max_age_minutes=max_age_minutes)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Periodic temp cleanup error (non-fatal): %s", exc)


async def _start_health_server(bot_name: str) -> web.AppRunner | None:
    """Start a lightweight HTTP health endpoint on $PORT for Railway web services."""
    if os.getenv("DISABLE_BOT_HEALTH_SERVER", "").strip() == "1":
        return None
    port_raw = os.getenv("PORT", "").strip()
    if not port_raw:
        return None
    try:
        port = int(port_raw)
    except ValueError:
        logger.warning("Invalid PORT env value %r; skipping health server.", port_raw)
        return None

    async def handle_health(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "service": bot_name,
                "uptime_seconds": round(time.monotonic() - _STARTED_AT, 1),
            }
        )

    app = web.Application()
    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/api/health", handle_health)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info("Health server listening on 0.0.0.0:%s", port)
    return runner


async def _prepare_telegram_session(bot: Bot, stop_event: asyncio.Event) -> bool:
    """Register commands and clear webhook with retry backoff for transient errors."""
    commands = [
        BotCommand(command="start", description="Start bot & open main menu"),
        BotCommand(command="help", description="Help & supported formats"),
        BotCommand(command="stats", description="View your download statistics"),
        BotCommand(command="cancel", description="Cancel active download"),
    ]
    delay = 3.0
    while not stop_event.is_set():
        try:
            await bot.set_my_commands(commands)
            await bot.delete_webhook(drop_pending_updates=True)
            return True
        except TelegramUnauthorizedError:
            logger.error(
                "Telegram rejected BOT_TOKEN (401 Unauthorized). "
                "Update BOT_TOKEN in your .env file or Railway Variables."
            )
            return False
        except TelegramRetryAfter as exc:
            wait = max(float(exc.retry_after), 2.0)
            logger.warning("Rate limited during startup; retrying in %.1fs...", wait)
            await asyncio.sleep(wait)
        except (TelegramNetworkError, TelegramServerError, OSError) as exc:
            logger.warning(
                "Temporary Telegram connection issue during startup (%s); retrying in %.1fs...",
                exc,
                delay,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)
    return False


def _register_signal_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event, dp: Dispatcher) -> None:
    def _request_stop(sig_name: str) -> None:
        if not stop_event.is_set():
            logger.info("Received %s — shutting down gracefully...", sig_name)
            stop_event.set()
            loop.create_task(dp.stop_polling())

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _request_stop, sig.name)
        except NotImplementedError:
            pass


async def _run_polling_resilient(
    dp: Dispatcher,
    bot: Bot,
    stop_event: asyncio.Event,
    **kwargs,
) -> int:
    """Keep polling resilient against Railway deploy conflicts and transient outages."""
    backoff = 5.0
    conflict_backoff = 15.0

    while not stop_event.is_set():
        try:
            logger.info("Bot polling started successfully.")
            await dp.start_polling(
                bot,
                handle_signals=False,
                **kwargs,
            )
            if stop_event.is_set():
                return 0
            # Unexpected clean return while not shutting down — pause and retry.
            await asyncio.sleep(3.0)
        except TelegramUnauthorizedError:
            logger.error(
                "Telegram rejected BOT_TOKEN (401 Unauthorized). Stopping bot to avoid crash loop."
            )
            return 1
        except TelegramConflictError:
            logger.warning(
                "TelegramConflictError: another instance is polling this BOT_TOKEN right now "
                "(common during overlapping Railway deploys or if running locally at the same time). "
                "Waiting %.0fs before retrying...",
                conflict_backoff,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=conflict_backoff)
                return 0
            except asyncio.TimeoutError:
                conflict_backoff = min(conflict_backoff * 1.5, 60.0)
        except TelegramRetryAfter as exc:
            wait = max(float(exc.retry_after), 2.0)
            logger.warning("Telegram flood limit hit; pausing %.1fs before retrying polling...", wait)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=wait)
                return 0
            except asyncio.TimeoutError:
                pass
        except (TelegramNetworkError, TelegramServerError, OSError) as exc:
            logger.warning(
                "Telegram network/server issue (%s); retrying polling in %.0fs...",
                exc,
                backoff,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                return 0
            except asyncio.TimeoutError:
                backoff = min(backoff * 2, 60.0)
        except asyncio.CancelledError:
            if stop_event.is_set():
                return 0
            raise
        except Exception:
            logger.exception("Unexpected polling error; retrying in %.0fs...", backoff)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                return 0
            except asyncio.TimeoutError:
                backoff = min(backoff * 2, 60.0)
    return 0


async def main() -> int:
    try:
        config = load_config(require_token=True, require_ffmpeg=False)
    except RuntimeError as exc:
        print(f"[FATAL] Configuration error: {exc}", file=sys.stderr, flush=True)
        return 1

    setup_logging(config.log_level)
    logger.info("Starting %s...", config.bot_name)
    logger.info("SQLite database path: %s", config.database_path)
    if config.ffmpeg_path:
        logger.info("FFmpeg detected at: %s", config.ffmpeg_path)
    else:
        logger.warning(
            "FFmpeg binary not found. Basic bot features work, but video remuxing and MP3 extraction require FFmpeg."
        )
    if not config.admin_ids:
        logger.warning("ADMIN_IDS is empty; Admin Mode commands will be inaccessible until configured.")

    cleanup_stale_temp_dirs(
        config.temp_dir,
        max_age_minutes=config.temp_cleanup_max_age_minutes,
    )

    health_runner: web.AppRunner | None = None
    try:
        health_runner = await _start_health_server(config.bot_name)
    except Exception as exc:
        logger.warning("Could not start optional health server (continuing): %s", exc)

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

    @dp.error()
    async def global_error_handler(event: ErrorEvent) -> bool:
        logger.exception("Unhandled exception while processing Telegram update: %s", event.exception)
        return True

    # Register global middleware for user tracking, ban checks, maintenance mode, and force-join lock
    context_mw = UserContextMiddleware(db=db, config=config)
    dp.message.outer_middleware(context_mw)
    dp.callback_query.outer_middleware(context_mw)

    # Router registration order matters: admin & start commands before catch-all URL handler
    dp.include_router(admin_router)
    dp.include_router(start_router)
    dp.include_router(callbacks_router)
    dp.include_router(download_router)

    stop_event = asyncio.Event()
    _register_signal_handlers(asyncio.get_running_loop(), stop_event, dp)

    cleanup_task = asyncio.create_task(
        _periodic_temp_cleanup(
            config.temp_dir,
            max_age_minutes=config.temp_cleanup_max_age_minutes,
        )
    )

    exit_code = 0
    try:
        ready = await _prepare_telegram_session(bot, stop_event)
        if not ready:
            exit_code = 0 if stop_event.is_set() else 1
            return exit_code

        exit_code = await _run_polling_resilient(
            dp,
            bot,
            stop_event,
            config=config,
            db=db,
            downloader=downloader,
            queue_manager=queue_manager,
            rate_limiter=rate_limiter,
        )
        return exit_code
    finally:
        cleanup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cleanup_task
        with contextlib.suppress(Exception):
            await db.close()
        with contextlib.suppress(Exception):
            await bot.session.close()
        if health_runner is not None:
            with contextlib.suppress(Exception):
                await health_runner.cleanup()
        logger.info("%s shut down cleanly.", config.bot_name)


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except (KeyboardInterrupt, SystemExit) as exc:
        if isinstance(exc, SystemExit):
            raise
        pass
