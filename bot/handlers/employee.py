"""Recording operations with currency commands."""

from __future__ import annotations

import re

from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
)

from bot.config import CURRENCIES, CURRENCY_BY_CODE, CURRENCY_BY_COMMAND, Currency
from bot.handlers.common import NO_DESKS
from bot.keyboards.desks import record_desk_keyboard
from bot.models import async_session
from bot.models.desk import Desk
from bot.services import OperationService
from bot.services.desk_access import ChatKind, DeskAccess, is_owner
from bot.services.notifications import notify_admins_about_operation
from bot.utils import format_amount, parse_amount_and_comment

router = Router(name="employee")

BAD_AMOUNT = "Некорректная сумма. Укажите целое число."


def _revert_keyboard(operation_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="↩️ Откатить",
                    callback_data=f"op:rev:{operation_id}",
                )
            ]
        ]
    )


def _parse_args(text: str | None) -> tuple[int, str | None] | None:
    """Amount and comment that follow the /command."""
    parts = (text or "").split(maxsplit=1)
    return parse_amount_and_comment(parts[1]) if len(parts) > 1 else None


async def _record_and_reply(
    bot: Bot,
    source: Message,
    user: User,
    desk: Desk,
    kind: ChatKind,
    currency: Currency,
    amount: int,
    comment: str | None,
    prompt: Message | None = None,
) -> None:
    """Store the operation, confirm it and notify the desk's admins.

    The confirmation replies to `source`, or replaces `prompt` when there is one.
    """
    async with async_session() as session:
        access = DeskAccess(session)
        admin = await access.is_desk_admin(user, desk.id)
        # Groups belong to one desk; a private chat may serve several, so name it there
        label = await access.label(desk) if kind == "private" else ""
        operation, new_balance = await OperationService(
            session, desk.id
        ).create_operation(
            telegram_user_id=user.id,
            username=user.username,
            full_name=user.full_name,
            chat_id=source.chat.id,
            chat_type=source.chat.type,
            currency=currency,
            amount=amount,
            comment=comment,
            is_admin_user=admin,
        )

    text = f"{label}✅ Запомнил. {format_amount(amount)}"
    if kind != "work":  # the balance is never shown in a work chat
        text += (
            f"\n{currency.emoji} Баланс: "
            f"{format_amount(new_balance)} {currency.title.lower()}"
        )
    if comment:
        text += f"\n💬 Комментарий: {comment}"

    kb = _revert_keyboard(operation.operation_id)
    if prompt is not None:
        await prompt.edit_text(text, reply_markup=kb)
    else:
        await source.reply(text, reply_markup=kb)

    async with async_session() as session:
        await notify_admins_about_operation(
            bot,
            operation,
            desk,
            session,
            exclude_user_id=user.id,
            exclude_chat_id=source.chat.id if kind == "admin" else None,
        )


async def _handle_currency_command(
    message: Message, command_text: str, bot: Bot
) -> None:
    currency = CURRENCY_BY_COMMAND.get(command_text)
    user = message.from_user
    if currency is None or user is None:
        return

    async with async_session() as session:
        access = DeskAccess(session)
        place = await access.resolve_chat(message.chat)
        if place is None:  # a group that belongs to no desk
            return

        desks: list[Desk] = []
        if place.kind == "private":
            desks = await access.admin_desks(user)
            if not desks:
                if is_owner(user):
                    await message.answer(NO_DESKS)
                return
        elif place.kind == "admin":
            if not await access.is_desk_admin(user, place.desk.id):  # type: ignore[union-attr]
                return
        elif not await access.can_record(user, place.desk):  # type: ignore[arg-type]
            await message.reply(
                "⛔ Операция не записана: вас нет в списке сотрудников этой кассы. "
                "Попросите администратора добавить вас."
            )
            return

    parsed = _parse_args(message.text)
    if parsed is None:
        await message.reply(BAD_AMOUNT)
        return
    amount, comment = parsed

    desk = place.desk or desks[0]
    if len(desks) > 1:
        # Never guess where the money goes
        await message.reply(
            f"{currency.emoji} {format_amount(amount)} {currency.title.lower()}\n"
            "В какую кассу записать?",
            reply_markup=record_desk_keyboard(desks, currency.code, amount),
        )
        return
    await _record_and_reply(
        bot, message, user, desk, place.kind, currency, amount, comment
    )


# ── Desk choice for operations sent in a private chat ─────────────

_NEW_RE = re.compile(r"^op:new:(\d+):(\w+):(-?\d+)$")

# Prompts being recorded right now: a double tap must not record twice. Once recorded,
# the prompt loses its desk buttons, so nothing has to survive a restart.
_in_progress: set[tuple[int, int]] = set()


@router.callback_query(lambda c: c.data == "op:new:cancel")
async def cb_cancel_record(callback: CallbackQuery) -> None:
    if isinstance(callback.message, Message):
        await callback.message.edit_text("✖️ Отменено, операция не записана.")
    await callback.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("op:new:"))
async def cb_record_to_desk(callback: CallbackQuery, bot: Bot) -> None:
    prompt = callback.message
    m = _NEW_RE.match(callback.data or "")
    source = prompt.reply_to_message if isinstance(prompt, Message) else None
    currency = CURRENCY_BY_CODE.get(m[2]) if m else None
    parsed = _parse_args(source.text) if source else None
    # The comment is taken from the original command, so it must still match the button
    if (
        not isinstance(prompt, Message)
        or m is None
        or source is None
        or currency is None
        or parsed is None
        or parsed[0] != int(m[3])
    ):
        await callback.answer(
            "Не нашёл исходную команду. Отправьте её ещё раз.", show_alert=True
        )
        return

    user = callback.from_user
    async with async_session() as session:
        desks = await DeskAccess(session).admin_desks(user)
    desk = next((d for d in desks if d.id == int(m[1])), None)
    if desk is None or prompt.chat.type != "private":
        await callback.answer("У вас нет доступа.", show_alert=True)
        return

    key = (prompt.chat.id, prompt.message_id)
    if key in _in_progress:
        await callback.answer()
        return
    _in_progress.add(key)
    try:
        await _record_and_reply(
            bot, source, user, desk, "private", currency, *parsed, prompt=prompt
        )
    finally:
        _in_progress.discard(key)
    await callback.answer()


def _register_currency_commands() -> None:
    for cur in CURRENCIES:
        cmd = cur.command

        async def handler(message: Message, bot: Bot, _cmd: str = cmd) -> None:
            await _handle_currency_command(message, _cmd, bot)

        router.message.register(handler, Command(cmd, ignore_case=True))


_register_currency_commands()
