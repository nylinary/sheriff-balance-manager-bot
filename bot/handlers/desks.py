"""Balance, history and export of a desk: commands and the desk picker buttons."""

from __future__ import annotations

import re

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.handlers.common import desk_for_admin_command, is_private
from bot.keyboards import history_keyboard
from bot.keyboards.desks import (
    ACTION_BALANCE,
    ACTION_EXPORT,
    ACTION_HISTORY,
    ACTION_MENU,
    desk_menu_keyboard,
)
from bot.models import async_session
from bot.models.desk import Desk
from bot.repositories import OperationRepo
from bot.services import BalanceService, HistoryService
from bot.services.desk_access import DeskAccess
from bot.services.export_excel import build_excel

router = Router(name="desks")

NO_ACCESS = "У вас нет доступа."

_USERNAME_RE = re.compile(r"[A-Za-z0-9_]{1,32}")


# ── Replies ───────────────────────────────────────────────────────


async def send_balance(message: Message, desk: Desk) -> None:
    async with async_session() as session:
        label = await DeskAccess(session).label(desk)
        text = await BalanceService(session, desk.id).get_wallet_text()
    await message.answer(label + text)


async def send_history(
    message: Message, desk: Desk, page: int = 1, username_filter: str | None = None
) -> None:
    async with async_session() as session:
        label = await DeskAccess(session).label(desk)
        operations, page, total_pages = await HistoryService(session, desk.id).get_page(
            page, username_filter
        )

    if not operations:
        empty = (
            "Операции по указанному пользователю не найдены."
            if username_filter
            else "История операций пуста."
        )
        await message.answer(label + empty)
        return

    kb = history_keyboard(operations, page, total_pages, desk.id, username_filter)
    await message.answer(f"{label}📋 История операций:", reply_markup=kb)


async def send_export(message: Message, desk: Desk) -> None:
    async with async_session() as session:
        label = await DeskAccess(session).label(desk)
        operations = await OperationRepo(session, desk.id).get_all()

    if not operations:
        await message.answer(f"{label}История операций пуста.")
        return

    buf, filename = build_excel(operations, desk.name if label else None)
    await message.answer_document(
        BufferedInputFile(buf.read(), filename=filename),
        caption=label.strip() or None,
    )


async def send_menu(message: Message, desk: Desk) -> None:
    await message.answer(f"🏦 {desk.name}", reply_markup=desk_menu_keyboard(desk.id))


# ── Commands ──────────────────────────────────────────────────────


@router.message(Command("касса", ignore_case=True))
async def cmd_desk(message: Message) -> None:
    if desk := await desk_for_admin_command(message, ACTION_MENU):
        await send_menu(message, desk)


@router.message(Command("кошелек", "дай", ignore_case=True))
async def cmd_wallet(message: Message) -> None:
    if desk := await desk_for_admin_command(message, ACTION_BALANCE):
        await send_balance(message, desk)


@router.message(Command("история", ignore_case=True))
async def cmd_history(message: Message, state: FSMContext) -> None:
    args = (message.text or "").split(maxsplit=1)
    username = args[1].strip().lstrip("@") if len(args) > 1 else None
    if username and not _USERNAME_RE.fullmatch(username):
        # Not a username; it also would not fit into callback data (64 bytes).
        username = "?"
    desk = await desk_for_admin_command(message, ACTION_HISTORY, username)
    if desk:
        await state.clear()
        await send_history(message, desk, username_filter=username)


@router.message(Command("выгрузка", "excel", ignore_case=True))
async def cmd_export(message: Message) -> None:
    if desk := await desk_for_admin_command(message, ACTION_EXPORT):
        await send_export(message, desk)


# ── Picker callbacks ──────────────────────────────────────────────

_ACTION_RE = re.compile(r"^d:(bal|hist|xls|menu):(\d+)(?::(.+))?$")


async def _run_action(callback: CallbackQuery, action: str, desk_id: int, arg=None):
    message = callback.message
    if not isinstance(message, Message):
        await callback.answer("Сообщение устарело, отправьте команду ещё раз.")
        return

    async with async_session() as session:
        desk = await DeskAccess(session).admin_action_desk(
            callback.from_user, message.chat, desk_id
        )
    if desk is None:
        await callback.answer(NO_ACCESS, show_alert=True)
        return

    if action == ACTION_BALANCE:
        await send_balance(message, desk)
    elif action == ACTION_HISTORY:
        await send_history(message, desk, username_filter=arg)
    elif action == ACTION_EXPORT:
        await send_export(message, desk)
    else:
        await send_menu(message, desk)
    await callback.answer()


@router.callback_query(lambda c: c.data and _ACTION_RE.match(c.data))
async def cb_action(callback: CallbackQuery) -> None:
    m = _ACTION_RE.match(callback.data or "")
    await _run_action(callback, m[1], int(m[2]), m[3])  # type: ignore[index]


@router.callback_query(lambda c: c.data == "d:all")
async def cb_all_balances(callback: CallbackQuery) -> None:
    """Balances of every desk the person administers — private chat only."""
    message = callback.message
    async with async_session() as session:
        desks = await DeskAccess(session).admin_desks(callback.from_user)
        if not desks or not isinstance(message, Message) or not is_private(message):
            await callback.answer(NO_ACCESS, show_alert=True)
            return
        parts = [
            f"🏦 {d.name}\n{await BalanceService(session, d.id).get_wallet_text()}"
            for d in desks
        ]
    await message.answer("\n\n".join(parts))
    await callback.answer()


@router.callback_query(lambda c: c.data == "w:show")
async def cb_wallet_legacy(callback: CallbackQuery) -> None:
    """«Кошелек» on operation cards sent before desks existed."""
    async with async_session() as session:
        desk_id = await DeskAccess(session).legacy_desk_id()
    await _run_action(callback, ACTION_BALANCE, desk_id)
