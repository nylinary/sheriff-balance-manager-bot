"""Dispatcher-level middlewares."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.types import Update

logger = logging.getLogger(__name__)


async def log_unhandled_updates(
    handler: Callable[[Update, dict[str, Any]], Awaitable[Any]],
    event: Update,
    data: dict[str, Any],
) -> Any:
    """Log what kind of update no handler matched — aiogram only logs its id."""
    result = await handler(event, data)
    if result is UNHANDLED:
        inner = event.event
        chat = getattr(inner, "chat", None)
        user = getattr(inner, "from_user", None)
        text = getattr(inner, "text", None)
        logger.info(
            "Unhandled update id=%s type=%s chat=%s user=%s content=%s text=%r",
            event.update_id,
            event.event_type,
            chat.id if chat else None,
            user.id if user else None,
            getattr(inner, "content_type", None),
            text[:64] if text else None,
        )
    return result
