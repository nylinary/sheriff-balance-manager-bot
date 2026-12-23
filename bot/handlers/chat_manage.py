"""Connect groups to desks: joining and leaving, /сотрудники and /админы."""

from __future__ import annotations

import html
import logging
import re

from aiogram import Bot, F, Router
from aiogram.filters import (
    ADMINISTRATOR,
    IS_NOT_MEMBER,
    MEMBER,
    ChatMemberUpdatedFilter,
    Command,
)
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message
from sqlalchemy.exc import IntegrityError

from bot.handlers.common import is_group
from bot.keyboards.desks import attach_chat_keyboard
from bot.models import async_session
from bot.models.desk import Desk
from bot.repositories.desk_repo import DeskRepo
from bot.services.desk_access import is_owner

router = Router(name="chat_manage")
logger = logging.getLogger(__name__)


@router.my_chat_member(
    ChatMemberUpdatedFilter(
        member_status_changed=IS_NOT_MEMBER >> (MEMBER | ADMINISTRATOR)
    )
)
async def on_bot_added(event: ChatMemberUpdated, bot: Bot) -> None:
    """Bot was added to a group chat."""
    if event.chat.type not in ("group", "supergroup"):
        return

    async with async_session() as session:
        known = await DeskRepo(session).get_by_chat(event.chat.id)
    if known is not None:  # e.g. a desk group that has just become a supergroup
        return

    # Only owners can add the bot
    if not is_owner(event.from_user):
        logger.warning(
            "Non-admin %s (%s) tried to add bot to chat %s. Leaving.",
            event.from_user.id,
            event.from_user.username,
            event.chat.id,
        )
        await bot.send_message(
            event.chat.id, "Только администратор бота может добавить меня в чат."
        )
        await bot.leave_chat(event.chat.id)
        return

    await bot.send_message(
        event.chat.id,
        "✅ Бот добавлен.\n\n"
        "Назначьте тип чата командой:\n"
        "  <code>/сотрудники</code> — рабочий чат кассы (здесь вносят операции)\n"
        "  <code>/админы</code> — админский чат кассы",
        parse_mode="HTML",
    )
    logger.info("Bot added to chat %s by admin %s", event.chat.id, event.from_user.id)


@router.my_chat_member(
    ChatMemberUpdatedFilter(
        member_status_changed=(MEMBER | ADMINISTRATOR) >> IS_NOT_MEMBER
    )
)
async def on_bot_removed(event: ChatMemberUpdated) -> None:
    """Bot was removed from a group chat: the desk keeps its data, not the chat."""
    async with async_session() as session:
        desk = await DeskRepo(session).get_by_chat(event.chat.id)
        if desk is None:
            return
        if desk.work_chat_id == event.chat.id:
            desk.work_chat_id = None
        else:
            desk.admin_chat_id = None
        await session.commit()
        logger.info("Chat %s detached from desk %s.", event.chat.id, desk.id)


@router.message(F.migrate_to_chat_id)
async def on_chat_migrated(message: Message) -> None:
    """A basic group became a supergroup, which changes its chat id."""
    async with async_session() as session:
        desk = await DeskRepo(session).get_by_chat(message.chat.id)
        if desk is None:
            return
        if desk.work_chat_id == message.chat.id:
            desk.work_chat_id = message.migrate_to_chat_id
        else:
            desk.admin_chat_id = message.migrate_to_chat_id
        await session.commit()
        logger.info(
            "Desk %s: chat %s became %s.",
            desk.id,
            message.chat.id,
            message.migrate_to_chat_id,
        )


# ── Chat type commands ───────────────────────────────────────────

_KIND_TITLE = {"work": "рабочий чат", "admin": "админский чат"}


def _describe(desk: Desk, chat_id: int) -> str:
    kind = "work" if desk.work_chat_id == chat_id else "admin"
    return f"{_KIND_TITLE[kind]} кассы «{desk.name}»"


async def _offer_desks(message: Message, kind: str) -> None:
    """Ask which desk the group belongs to. Occupied desks are never offered."""
    if not is_group(message) or not is_owner(message.from_user):
        return

    async with async_session() as session:
        repo = DeskRepo(session)
        current = await repo.get_by_chat(message.chat.id)
        desks = await repo.list_all()

    if current is not None:
        await message.answer(f"ℹ️ Этот чат уже — {_describe(current, message.chat.id)}.")
        return

    free = [d for d in desks if getattr(d, f"{kind}_chat_id") is None]
    if kind == "admin" and not free:
        await message.answer(
            "Нет кассы без админского чата. Сначала создайте кассу: добавьте бота "
            "в рабочую группу и напишите там /сотрудники."
        )
        return

    await message.answer(
        f"Этот чат — {_KIND_TITLE[kind]}. Какой кассы?",
        reply_markup=attach_chat_keyboard(free, kind),
    )


@router.message(Command("сотрудники", ignore_case=True))
async def cmd_set_work_chat(message: Message) -> None:
    await _offer_desks(message, "work")


@router.message(Command("админы", ignore_case=True))
async def cmd_set_admin_chat(message: Message) -> None:
    await _offer_desks(message, "admin")


_ATTACH_RE = re.compile(r"^c:(work|admin):(\d+|new)$")


@router.callback_query(lambda c: c.data and c.data.startswith("c:"))
async def cb_attach_chat(callback: CallbackQuery) -> None:
    prompt = callback.message
    if not isinstance(prompt, Message) or not is_owner(callback.from_user):
        await callback.answer("У вас нет доступа.", show_alert=True)
        return
    if callback.data == "c:cancel":
        await prompt.edit_text("✖️ Отменено.")
        await callback.answer()
        return
    m = _ATTACH_RE.match(callback.data or "")
    if m is None or not is_group(prompt):
        await callback.answer()
        return

    kind, target, chat_id = m[1], m[2], prompt.chat.id
    async with async_session() as session:
        repo = DeskRepo(session)
        current = await repo.get_by_chat(chat_id)
        if current is not None:
            await callback.answer(
                f"Этот чат уже — {_describe(current, chat_id)}.", show_alert=True
            )
            return

        if target == "new":
            desk = await repo.create(await repo.free_name(prompt.chat.title))
        else:
            desk = await repo.get(int(target))
        if desk is None or getattr(desk, f"{kind}_chat_id") is not None:
            await callback.answer(
                "У этой кассы такой чат уже есть. Повторите команду.", show_alert=True
            )
            return

        setattr(desk, f"{kind}_chat_id", chat_id)
        try:
            await session.commit()
        except IntegrityError:  # two people attached chats at the same moment
            await callback.answer("Не получилось, повторите команду.", show_alert=True)
            return

    logger.info(
        "Chat %s became the %s chat of desk %s by %s",
        chat_id,
        kind,
        desk.id,
        callback.from_user.id,
    )
    text = f"✅ Готово: это {_KIND_TITLE[kind]} кассы «{html.escape(desk.name)}»."
    if kind == "work" and desk.admin_chat_id is None:
        text += (
            "\n\nБаланс, историю и выгрузку админы смотрят в личке с ботом. "
            "Чтобы завести отдельный админский чат, добавьте бота в другую группу "
            "и напишите там <code>/админы</code>."
        )
    await prompt.edit_text(text, parse_mode="HTML")
    await callback.answer()
