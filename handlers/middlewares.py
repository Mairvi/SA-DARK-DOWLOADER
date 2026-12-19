"""Middleware for user registration, ban enforcement, maintenance mode, and force-join lock."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import BotConfig
from database.db import Database
from keyboards.inline import force_join_keyboard
from services.force_join import build_force_join_text, check_user_membership
from utils.formatters import escape_html


class UserContextMiddleware(BaseMiddleware):
    """Registers users, enforces ban rules, maintenance mode, and required group joins."""

    def __init__(self, db: Database, config: BotConfig) -> None:
        self._db = db
        self._config = config

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = None
        if isinstance(event, (Message, CallbackQuery)):
            tg_user = event.from_user

        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        is_admin = self._config.is_admin(tg_user.id, tg_user.username)
        data["is_admin"] = is_admin

        bot_settings = await self._db.get_bot_settings(self._config)
        data["bot_settings"] = bot_settings

        record = await self._db.upsert_user(
            user_id=tg_user.id,
            username=tg_user.username,
            full_name=tg_user.full_name,
        )

        if record.is_banned and not is_admin:
            reason_line = (
                f"\nReason: <i>{escape_html(record.ban_reason)}</i>"
                if record.ban_reason
                else ""
            )
            ban_msg = (
                "🚫 <b>Access Restricted</b>\n\n"
                "Your account has been restricted from using this bot."
                f"{reason_line}\n\n"
                f"Contact support: {escape_html(bot_settings.support_contact)}"
            )
            if isinstance(event, CallbackQuery):
                await event.answer("Your account is restricted.", show_alert=True)
            elif isinstance(event, Message):
                await event.answer(ban_msg)
            return None

        if not is_admin and bot_settings.maintenance_mode:
            maint_msg = (
                "🔧 <b>Scheduled Maintenance</b>\n\n"
                f"<b>{escape_html(bot_settings.bot_name)}</b> is currently undergoing maintenance "
                "to improve speed and reliability.\n"
                "Please try again shortly."
            )
            if isinstance(event, CallbackQuery):
                await event.answer("Bot is currently in maintenance mode.", show_alert=True)
            elif isinstance(event, Message):
                await event.answer(maint_msg)
            return None

        # Force-Join Gate: non-admin users must join configured required groups to unlock the bot.
        if not is_admin and bot_settings.force_join_enabled:
            is_verify_callback = (
                isinstance(event, CallbackQuery) and (event.data or "").startswith("fg:")
            )
            is_cancel_command = (
                isinstance(event, Message)
                and bool(event.text and event.text.strip().lower().startswith("/cancel"))
            )
            is_job_cancel = (
                isinstance(event, CallbackQuery) and (event.data or "").startswith("job:")
            )
            if not is_verify_callback and not is_cancel_command and not is_job_cancel:
                bot = data.get("bot")
                if bot is not None:
                    check = await check_user_membership(bot, self._db, tg_user.id, self._config)
                    if not check.unlocked:
                        lock_text = build_force_join_text(check)
                        lock_kb = force_join_keyboard(check)
                        if isinstance(event, CallbackQuery):
                            await event.answer(
                                f"Join the required groups to unlock ({check.joined_count}/{check.required_count} joined).",
                                show_alert=True,
                            )
                            if event.message is not None:
                                try:
                                    await event.message.answer(lock_text, reply_markup=lock_kb)
                                except Exception:
                                    pass
                        elif isinstance(event, Message):
                            await event.answer(lock_text, reply_markup=lock_kb)
                        return None

        return await handler(event, data)
