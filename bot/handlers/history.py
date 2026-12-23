"""History browsing with inline pagination — desk admins only."""

from __future__ import annotations

import re
import zoneinfo

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.config import CURRENCY_BY_CODE, settings
from bot.handlers.desks import NO_ACCESS, send_history
from bot.keyboards import history_keyboard, operation_card_keyboard
from bot.models import async_session
from bot.models.desk import Desk
from bot.repositories import get_operation_desk_id
from bot.services import HistoryService
from bot.services.desk_access import DeskAccess
from bot.utils import format_amount

router = Router(name="history")


class PageInputState(StatesGroup):
    waiting_page = State()


async def _authorized_desk(
    callback: CallbackQuery, desk_id: int | str | None
) -> Desk | None:
    """The desk if the person may browse it here; otherwise answers with a refusal."""
    async with async_session() as session:
        access = DeskAccess(session)
        if desk_id is None:  # button sent before desks existed
            desk_id = await access.legacy_desk_id()
        desk = (
            await access.admin_action_desk(
                callback.from_user, callback.message.chat, int(desk_id)
            )
            if callback.message
            else None
        )
    if desk is None:
        await callback.answer(NO_ACCESS, show_alert=True)
    return desk


# ── Pagination callbacks ──────────────────────────────────────────

_PAGE_RE = re.compile(r"^h:p:(?:d(\d+):)?(\d+):(all|u:(.+))$")


@router.callback_query(lambda c: c.data and c.data.startswith("h:p:"))
async def cb_history_page(callback: CallbackQuery) -> None:
    m = _PAGE_RE.match(callback.data or "")
    if not m:
        await callback.answer()
        return

    desk = await _authorized_desk(callback, m.group(1))
    if desk is None:
        return

    page = int(m.group(2))
    username_filter = m.group(4)  # None if "all"

    async with async_session() as session:
        svc = HistoryService(session, desk.id)
        operations, page, total_pages = await svc.get_page(page, username_filter)

    if not operations:
        await callback.answer("Нет операций.", show_alert=True)
        return

    kb = history_keyboard(operations, page, total_pages, desk.id, username_filter)
    await callback.message.edit_reply_markup(reply_markup=kb)  # type: ignore[union-attr]
    await callback.answer()


# ── Goto page (FSM) ──────────────────────────────────────────────

_GOTO_RE = re.compile(r"^h:goto:(?:d(\d+):)?(all|u:(.+))$")


@router.callback_query(lambda c: c.data and c.data.startswith("h:goto"))
async def cb_goto_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    m = _GOTO_RE.match(callback.data or "")
    if not m:
        await callback.answer()
        return

    desk = await _authorized_desk(callback, m.group(1))
    if desk is None:
        return

    await state.set_state(PageInputState.waiting_page)
    await state.update_data(username_filter=m.group(3), desk_id=desk.id)
    await callback.message.answer("Введите номер страницы:")  # type: ignore[union-attr]
    await callback.answer()


@router.message(PageInputState.waiting_page)
async def on_page_number(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    username_filter = data.get("username_filter")

    text = (message.text or "").strip()
    if not text.isdigit():
        await message.reply("Некорректный номер страницы.")
        await state.clear()
        return

    await state.clear()

    async with async_session() as session:
        access = DeskAccess(session)
        # State saved before desks existed has no desk_id
        desk_id = data.get("desk_id") or await access.legacy_desk_id()
        desk = (
            await access.admin_action_desk(message.from_user, message.chat, desk_id)
            if message.from_user
            else None
        )
    if desk is None:
        return

    await send_history(message, desk, int(text), username_filter)


# ── Open operation card ──────────────────────────────────────────

_OP_RE = re.compile(r"^h:op:(\d+)$")


@router.callback_query(lambda c: c.data and c.data.startswith("h:op:"))
async def cb_open_operation(callback: CallbackQuery) -> None:
    m = _OP_RE.match(callback.data or "")
    if not m:
        await callback.answer()
        return

    operation_id = int(m.group(1))

    async with async_session() as session:
        desk_id = await get_operation_desk_id(session, operation_id)
    if desk_id is None:
        await callback.answer("Операция не найдена.", show_alert=True)
        return

    desk = await _authorized_desk(callback, desk_id)
    if desk is None:
        return

    async with async_session() as session:
        desk_label = await DeskAccess(session).label(desk)
        op = await HistoryService(session, desk.id).get_operation(operation_id)
    if op is None:
        await callback.answer("Операция не найдена.", show_alert=True)
        return

    tz = zoneinfo.ZoneInfo(settings.timezone)
    created = op.created_at
    if created and created.tzinfo:
        created = created.astimezone(tz)
    date_str = created.strftime("%d.%m.%Y %H:%M") if created else "—"

    cur = CURRENCY_BY_CODE.get(op.currency_code)
    cur_title = cur.title if cur else op.currency_title

    status = "откатана" if op.is_reverted else "активна"
    uname = f"@{op.username}" if op.username else "—"

    revert_info = ""
    if op.revert_parent_operation_id:
        revert_info = f"\nОткат операции: #{op.revert_parent_operation_id}"

    reverted_by_info = ""
    if op.is_reverted and op.reverted_by_telegram_id:
        rb_name = (
            f"@{op.reverted_by_username}"
            if op.reverted_by_username
            else (op.reverted_by_full_name or "—")
        )
        reverted_by_info = f"\nОткатил: {rb_name}"

    comment_info = f"\nКомментарий: {op.comment}" if op.comment else ""

    text = (
        f"{desk_label}"
        f"ID операции: {op.operation_id}\n"
        f"Дата: {date_str}\n"
        f"Пользователь: {uname}\n"
        f"Имя: {op.full_name or '—'}\n"
        f"Telegram ID: {op.telegram_user_id}\n"
        f"Валюта: {cur_title}\n"
        f"Сумма: {format_amount(op.amount)}\n"
        f"Тип: {op.operation_type.value}\n"
        f"Статус: {status}"
        f"{revert_info}"
        f"{reverted_by_info}"
        f"{comment_info}"
    )

    kb = operation_card_keyboard(op.operation_id, op.is_reverted, desk_id=desk.id)
    await callback.message.answer(text, reply_markup=kb)  # type: ignore[union-attr]
    await callback.answer()


# ── Noop callback ─────────────────────────────────────────────────


@router.callback_query(lambda c: c.data == "h:noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()
