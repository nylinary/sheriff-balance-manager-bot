"""What Telegram knows about desk groups, cached so pages stay fast."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

logger = logging.getLogger(__name__)

_TTL_SECONDS = 120
_TIMEOUT_SECONDS = 5
_STATUS_TITLES = {
    "creator": "владелец группы",
    "administrator": "админ группы",
    "member": "в группе",
    "restricted": "в группе",
    "left": "не в группе",
    "kicked": "заблокирован в группе",
}


@dataclass(frozen=True, slots=True)
class ChatInfo:
    title: str
    members: int | None  # excluding the bot itself; None when unavailable


class TelegramInfo:
    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._cache: dict[tuple, tuple[float, Any]] = {}
        self._limit = asyncio.Semaphore(10)

    async def _cached(self, key: tuple, load: Callable[[], Awaitable[Any]]) -> Any:
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        try:
            async with self._limit:
                value = await asyncio.wait_for(load(), _TIMEOUT_SECONDS)
        except (TelegramAPIError, TimeoutError) as e:
            logger.info("Telegram info %s unavailable: %s", key, e)
            value = None
        self._cache[key] = (time.monotonic() + _TTL_SECONDS, value)
        return value

    async def chat(self, chat_id: int | None) -> ChatInfo | None:
        if chat_id is None:
            return None

        async def load() -> ChatInfo:
            chat = await self.bot.get_chat(chat_id)
            count = await self.bot.get_chat_member_count(chat_id)
            return ChatInfo(chat.title or str(chat_id), max(count - 1, 0))

        info = await self._cached(("chat", chat_id), load)
        return info or ChatInfo(f"Чат {chat_id}", None)

    async def member_status(self, chat_id: int | None, user_id: int | None) -> str:
        """Human-readable membership; empty when unknown."""
        if chat_id is None or user_id is None:
            return ""

        async def load() -> str:
            member = await self.bot.get_chat_member(chat_id, user_id)
            return _STATUS_TITLES.get(
                str(getattr(member.status, "value", member.status)), ""
            )

        return await self._cached(("member", chat_id, user_id), load) or ""
