"""Catch-all handlers — must be included last."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import CallbackQuery

router = Router(name="fallback")
logger = logging.getLogger(__name__)


@router.callback_query()
async def cb_unknown(callback: CallbackQuery) -> None:
    """Answer any callback no other handler took, so the button stops spinning."""
    chat_id = callback.message.chat.id if callback.message else None
    logger.warning(
        "Unhandled callback data=%r from user %s in chat %s",
        callback.data,
        callback.from_user.id,
        chat_id,
    )
    await callback.answer("Кнопка устарела или недоступна.", show_alert=True)
