import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.redis import RedisStorage

import sqlalchemy

from bot.config import settings
from bot.handlers import setup_routers
from bot.middlewares import log_unhandled_updates
from bot.models.base import engine, Base
from bot.models.schema import ensure_desks_schema
from bot.web import start_web

import bot.models  # noqa: F401 — register all models

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)


async def on_startup() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            sqlalchemy.text("CREATE SEQUENCE IF NOT EXISTS operation_id_seq START 1")
        )
        # Add columns added after the initial schema if they don't exist yet
        for col, col_type in [
            ("reverted_by_telegram_id", "BIGINT"),
            ("reverted_by_username", "VARCHAR(255)"),
            ("reverted_by_full_name", "VARCHAR(512)"),
            ("comment", "VARCHAR(500)"),
        ]:
            await conn.execute(
                sqlalchemy.text(
                    f"ALTER TABLE operations ADD COLUMN IF NOT EXISTS {col} {col_type}"
                )
            )
        await conn.run_sync(ensure_desks_schema)
    logger.info("Database tables ensured.")


async def main() -> None:
    # Ping idle connections before use: a connection silently dropped by
    # the server otherwise fails the next FSM read and the update is lost.
    storage = RedisStorage.from_url(
        settings.redis_dsn,
        connection_kwargs={"health_check_interval": 30, "socket_keepalive": True},
    )
    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=None))
    dp = Dispatcher(storage=storage)

    dp.update.outer_middleware(log_unhandled_updates)

    root_router = setup_routers()
    dp.include_router(root_router)

    await on_startup()
    web = await start_web(bot)

    logger.info("Starting bot polling…")
    try:
        await dp.start_polling(bot)
    finally:
        if web is not None:
            await web.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
