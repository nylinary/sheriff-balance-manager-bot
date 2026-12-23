"""Database and a fake Telegram, so tests drive the bot through real updates."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatFullInfo,
    ChatMemberMember,
    Message,
    Update,
    User,
)
from sqlalchemy import text
from sqlalchemy.engine import make_url

from bot.__main__ import on_startup
from bot.config import settings
from bot.handlers import setup_routers
from bot.models import Desk, Operation, async_session, engine
from bot.repositories import BalanceRepo, DeskRepo, OperationRepo

OWNER = User(id=1, is_bot=False, first_name="Owner", username="owner")
ANNA = User(id=11, is_bot=False, first_name="Anna", username="anna")
BORIS = User(id=22, is_bot=False, first_name="Boris", username="boris")

WORK_1, ADMIN_1 = -101, -102
WORK_2, ADMIN_2 = -201, -202


class FakeTelegram(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[Any] = []
        self._ids = itertools.count(1000)

    async def make_request(self, bot, method, timeout=None):  # noqa: ANN001
        self.sent.append(method)
        name = type(method).__name__
        if name in ("SendMessage", "SendDocument", "EditMessageText"):
            chat_id = method.chat_id
            return Message(
                message_id=getattr(method, "message_id", None) or next(self._ids),
                date=datetime.now(timezone.utc),
                chat=Chat(id=chat_id, type="private" if chat_id > 0 else "group"),
                text=getattr(method, "text", None),
                reply_markup=method.reply_markup,
            ).as_(bot)
        if name == "GetChat":
            return ChatFullInfo.model_construct(id=method.chat_id, title="Группа <b>")
        if name == "GetChatMemberCount":
            return 5
        if name == "GetChatMember":
            return ChatMemberMember(user=ANNA)
        return True

    async def stream_content(self, *a, **k):  # noqa: ANN002, ANN003
        yield b""

    async def close(self) -> None: ...


@dataclass
class Reply:
    """What the bot did in answer to one update."""

    calls: list[Any]

    def texts(self, chat_id: int | None = None) -> str:
        return "\n---\n".join(
            c.text
            for c in self.calls
            if type(c).__name__ in ("SendMessage", "EditMessageText")
            and (chat_id is None or c.chat_id == chat_id)
        )

    @property
    def chats(self) -> set[int]:
        return {c.chat_id for c in self.calls if hasattr(c, "chat_id")}

    @property
    def alert(self) -> str | None:
        for c in self.calls:
            if type(c).__name__ == "AnswerCallbackQuery" and c.show_alert:
                return c.text
        return None

    @property
    def documents(self) -> list[Any]:
        return [c for c in self.calls if type(c).__name__ == "SendDocument"]

    def buttons(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for c in self.calls:
            markup = getattr(c, "reply_markup", None)
            for row in markup.inline_keyboard if markup else []:
                found.update({b.text: b.callback_data for b in row})
        assert all(len(d.encode()) <= 64 for d in found.values())
        return found


@dataclass
class Client:
    dp: Dispatcher
    bot: Bot
    tg: FakeTelegram
    _ids: Any = field(default_factory=lambda: itertools.count(1))

    def message(self, user: User, chat_id: int, body: str | None, **extra) -> Message:
        kind = "private" if chat_id > 0 else "group"
        return Message(
            message_id=next(self._ids),
            date=datetime.now(timezone.utc),
            chat=Chat(id=chat_id, type=kind, title=extra.pop("title", None)),
            from_user=user,
            text=body,
            **extra,
        )

    async def feed(self, **update) -> Reply:
        before = len(self.tg.sent)
        await self.dp.feed_update(self.bot, Update(update_id=next(self._ids), **update))
        return Reply(self.tg.sent[before:])

    async def say(self, user: User, chat_id: int, body: str, **extra) -> Reply:
        return await self.feed(message=self.message(user, chat_id, body, **extra))

    def press_event(
        self, user: User, chat_id: int, data: str, reply_to: str | None = None, **extra
    ) -> CallbackQuery:
        source = self.message(user, chat_id, reply_to) if reply_to else None
        bot_user = User(id=42, is_bot=True, first_name="Bot")
        prompt = self.message(
            bot_user, chat_id, "prompt", reply_to_message=source, **extra
        )
        return CallbackQuery(
            id=str(next(self._ids)),
            from_user=user,
            chat_instance="x",
            message=prompt,
            data=data,
        )

    async def press(self, user: User, chat_id: int, data: str, **kw) -> Reply:
        return await self.feed(
            callback_query=self.press_event(user, chat_id, data, **kw)
        )


@pytest_asyncio.fixture(scope="session")
async def database():
    url = make_url(settings.postgres_dsn)
    assert url.database and url.database.endswith("_test"), "refusing a non-test DB"
    admin = await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database="postgres",
    )
    if not await admin.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", url.database
    ):
        await admin.execute(f'CREATE DATABASE "{url.database}"')
    await admin.close()
    yield
    await engine.dispose()


async def wipe() -> None:
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))


@pytest_asyncio.fixture
async def empty_db(database):
    await wipe()


@pytest_asyncio.fixture
async def db(empty_db):
    await on_startup()


@pytest_asyncio.fixture
async def desks(db) -> tuple[Desk, Desk]:
    """Two desks, each with its own work and admin chats."""
    async with async_session() as session:
        repo = DeskRepo(session)
        first, second = await repo.create("Касса 1"), await repo.create("Касса 2")
        first.work_chat_id, first.admin_chat_id = WORK_1, ADMIN_1
        second.work_chat_id, second.admin_chat_id = WORK_2, ADMIN_2
        await session.commit()
    return first, second


@pytest.fixture(scope="session")
def _dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(setup_routers())  # routers can be attached only once
    return dp


@pytest_asyncio.fixture
async def client(_dispatcher) -> Client:
    tg = FakeTelegram()
    _dispatcher.storage.storage.clear()
    return Client(_dispatcher, Bot("42:test-token", session=tg), tg)


async def operations(desk: Desk) -> list[Operation]:
    async with async_session() as session:
        return await OperationRepo(session, desk.id).get_all()


async def balance(desk: Desk, code: str = "rub") -> int:
    async with async_session() as session:
        return (await BalanceRepo(session, desk.id).get_amounts()).get(code, 0)
