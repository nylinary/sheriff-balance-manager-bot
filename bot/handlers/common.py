"""Shared helpers and /start, /инфо, /счета handlers."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from bot.config import CURRENCIES
from bot.keyboards.desks import desk_picker_keyboard
from bot.models import async_session
from bot.models.desk import Desk
from bot.repositories.user_repo import UserRepo
from bot.services.desk_access import DeskAccess, is_owner

router = Router(name="common")

NO_DESKS = (
    "Касс пока нет. Добавьте бота в группу и напишите там "
    "/сотрудники, чтобы создать кассу."
)


def is_private(message: Message) -> bool:
    return message.chat.type == "private"


def is_group(message: Message) -> bool:
    return message.chat.type in ("group", "supergroup")


async def is_any_admin(message: Message) -> bool:
    """Owner, or admin of at least one desk."""
    if is_owner(message.from_user):
        return True
    async with async_session() as session:
        return bool(await DeskAccess(session).admin_desks(message.from_user))


async def desk_for_admin_command(
    message: Message, action: str, arg: str | None = None
) -> Desk | None:
    """The desk an admin command applies to.

    In an admin chat it is that chat's desk. In a private chat it is the person's only
    desk; with several desks the picker is shown and None is returned. Everywhere else
    (including work chats) the command is ignored.
    """
    async with async_session() as session:
        access = DeskAccess(session)
        place = await access.resolve_chat(message.chat)
        if place is None or place.kind == "work" or message.from_user is None:
            return None

        if place.desk is not None:
            allowed = await access.is_desk_admin(message.from_user, place.desk.id)
            return place.desk if allowed else None

        desks = await access.admin_desks(message.from_user)

    if len(desks) == 1:
        return desks[0]
    if desks:
        await message.answer(
            "Какая касса?", reply_markup=desk_picker_keyboard(desks, action, arg)
        )
    elif is_owner(message.from_user):
        await message.answer(NO_DESKS)
    else:
        await message.reply("У вас нет доступа к этой команде.")
    return None


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    if not is_private(message):
        return

    if not await is_any_admin(message):
        await message.answer("У вас нет доступа к этому боту.")
        return

    # Save the admin so notifications can be sent to admins known only by username
    user = message.from_user
    async with async_session() as session:
        await UserRepo(session).get_or_create(
            telegram_id=user.id,  # type: ignore[union-attr]
            username=user.username,  # type: ignore[union-attr]
            full_name=user.full_name,  # type: ignore[union-attr]
        )
        await session.commit()

    currency_lines = "\n".join(
        f"  {c.emoji} {c.title} — <code>/{c.command}</code>" for c in CURRENCIES
    )

    text = (
        "👋 Добро пожаловать в <b>Sheriff Balance Manager</b>!\n\n"
        "Бот для учёта мультивалютных операций.\n\n"
        f"💰 <b>Внесение операций</b> (после команды укажите сумму):\n{currency_lines}\n\n"
        "<code>/счета</code> — список доступных валют\n\n"
        "Положительная сумма — приход, отрицательная — расход.\n\n"
        "🔑 <b>Управление:</b>\n"
        "  <code>/касса</code> — выбрать кассу\n"
        "  <code>/дай</code> — текущие балансы\n"
        "  <code>/история</code> — история операций\n"
        "  <code>/выгрузка</code> — выгрузка в Excel"
    )
    await message.answer(text, parse_mode="HTML")


_SETUP_HELP = (
    "⚙️ <b>Настройка групп:</b>\n"
    "  <code>/сотрудники</code> — сделать чат рабочим чатом кассы\n"
    "  <code>/админы</code> — сделать чат админским чатом кассы\n\n"
    "<code>/инфо</code> — эта справка"
)


@router.message(Command("инфо", ignore_case=True))
async def cmd_info(message: Message) -> None:
    if is_private(message):
        if not await is_any_admin(message):
            return
        admin_help = True
    else:
        async with async_session() as session:
            place = await DeskAccess(session).resolve_chat(message.chat)
        admin_help = place is not None and place.kind == "admin"

    currency_lines = "\n".join(
        f"  {c.emoji} {c.title} — <code>/{c.command} [сумма]</code>" for c in CURRENCIES
    )

    if admin_help:
        text = (
            "ℹ️ <b>Доступные команды:</b>\n\n"
            f"💰 <b>Операции</b> (после команды укажите сумму):\n{currency_lines}\n\n"
            "<code>/счета</code> — список доступных валют\n"
            "<code>/касса</code> — выбрать кассу (в личке с ботом)\n"
            "<code>/дай</code> — текущие балансы\n"
            "<code>/история</code> — история операций\n"
            "<code>/выгрузка</code> — выгрузка в Excel\n\n"
            f"{_SETUP_HELP}"
        )
    else:
        text = (
            "ℹ️ <b>Доступные команды:</b>\n\n"
            f"💰 <b>Операции</b> (положительная сумма — приход, отрицательная — расход):\n{currency_lines}\n\n"
            "<code>/счета</code> — список доступных валют\n\n"
            f"{_SETUP_HELP}"
        )
    await message.answer(text, parse_mode="HTML")


@router.message(Command("счета", ignore_case=True))
async def cmd_currencies(message: Message) -> None:
    if is_private(message) and not await is_any_admin(message):
        return

    lines = "\n".join(
        f"{c.emoji} <b>{c.title}</b> — <code>/{c.command}</code>" for c in CURRENCIES
    )
    text = f"💰 <b>Доступные валюты:</b>\n\n{lines}\n\nПосле команды укажите сумму."
    await message.answer(text, parse_mode="HTML")
