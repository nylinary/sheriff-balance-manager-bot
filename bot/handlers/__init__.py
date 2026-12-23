from aiogram import Router

from bot.handlers.admin import router as admin_router
from bot.handlers.chat_manage import router as chat_manage_router
from bot.handlers.common import router as common_router
from bot.handlers.desks import router as desks_router
from bot.handlers.employee import router as employee_router
from bot.handlers.fallback import router as fallback_router
from bot.handlers.history import router as history_router


def setup_routers() -> Router:
    root = Router()
    # /start first
    root.include_router(common_router)
    # chat_manage — handles bot join/leave events
    root.include_router(chat_manage_router)
    # Revert, balance/history/export before employee commands
    root.include_router(admin_router)
    root.include_router(desks_router)
    root.include_router(history_router)
    root.include_router(employee_router)
    # Catch-all — must stay last
    root.include_router(fallback_router)
    return root
