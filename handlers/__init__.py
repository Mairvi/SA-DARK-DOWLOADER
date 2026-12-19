"""Telegram update handlers for SAHIL OFFICIAL DOWNLOADER."""

from handlers.admin import router as admin_router
from handlers.callbacks import router as callbacks_router
from handlers.download import router as download_router
from handlers.middlewares import UserContextMiddleware
from handlers.start import router as start_router

__all__ = [
    "admin_router",
    "callbacks_router",
    "download_router",
    "start_router",
    "UserContextMiddleware",
]
