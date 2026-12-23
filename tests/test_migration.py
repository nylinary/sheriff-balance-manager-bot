"""Upgrading a database created by the single-desk version."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from bot.__main__ import on_startup
from bot.models import engine

LEGACY = """
CREATE TYPE userrole AS ENUM ('admin', 'employee');
CREATE TYPE operationtype AS ENUM ('income', 'expense', 'revert');
CREATE TABLE users (id SERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL,
  username VARCHAR(255), full_name VARCHAR(512), role userrole NOT NULL,
  is_active BOOLEAN NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE bot_settings (key VARCHAR(64) PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE balances (id SERIAL PRIMARY KEY, currency_code VARCHAR(32) NOT NULL,
  amount BIGINT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE UNIQUE INDEX ix_balances_currency_code ON balances (currency_code);
CREATE TABLE operations (id SERIAL PRIMARY KEY, operation_id INTEGER NOT NULL,
  telegram_user_id BIGINT NOT NULL, username VARCHAR(255), full_name VARCHAR(512),
  role_snapshot VARCHAR(32), chat_id BIGINT NOT NULL, chat_type VARCHAR(32) NOT NULL,
  currency_code VARCHAR(32) NOT NULL, currency_title VARCHAR(128) NOT NULL,
  currency_command VARCHAR(64) NOT NULL, amount BIGINT NOT NULL,
  operation_type operationtype NOT NULL, is_reverted BOOLEAN NOT NULL,
  reverted_operation_id INTEGER, revert_parent_operation_id INTEGER,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), meta_json JSON);
"""
INSERT_OP = """INSERT INTO operations (operation_id, telegram_user_id, chat_id,
  chat_type, currency_code, currency_title, currency_command, amount, operation_type,
  is_reverted) VALUES ({id}, 5, -10, 'group', 'rub', 'Руб', 'руб', 100, 'income', false)
"""


async def run(sql: str) -> None:
    async with engine.begin() as conn:
        for statement in filter(str.strip, sql.split(";")):
            await conn.execute(text(statement))


async def rows(sql: str) -> list[tuple]:
    async with engine.connect() as conn:
        return [tuple(r) for r in (await conn.execute(text(sql))).all()]


async def test_existing_data_becomes_the_first_desk(empty_db):
    await run(LEGACY + INSERT_OP.format(id=1))
    await run("INSERT INTO balances (currency_code, amount) VALUES ('rub', 100)")
    await run(
        "INSERT INTO bot_settings VALUES ('work_chat_id','-10'),('admin_chat_id','-20')"
    )

    for _ in range(2):  # every start runs it
        await on_startup()
        assert await rows(
            "SELECT id, name, work_chat_id, admin_chat_id, members_only FROM desks"
        ) == [(1, "Касса 1", -10, -20, False)]
        assert await rows("SELECT desk_id, amount FROM operations") == [(1, 100)]
        assert await rows("SELECT desk_id, amount FROM balances") == [(1, 100)]

    # the previous version, still running during a deploy, writes to the first desk
    await run(INSERT_OP.format(id=2))
    assert await rows("SELECT DISTINCT desk_id FROM operations") == [(1,)]

    await run("INSERT INTO desks (name, members_only) VALUES ('Касса 2', false)")
    await run(
        "INSERT INTO balances (desk_id, currency_code, amount) VALUES (2, 'rub', 1)"
    )
    with pytest.raises(IntegrityError):
        await run(
            "INSERT INTO balances (desk_id, currency_code, amount) VALUES (2, 'rub', 1)"
        )


async def test_fresh_database_has_no_desks(empty_db):
    await on_startup()
    assert await rows("SELECT * FROM desks") == []
    with pytest.raises(IntegrityError):
        await run(INSERT_OP.format(id=1))
