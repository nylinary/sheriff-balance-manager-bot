"""Reverting an operation: by a desk admin or by the operation's author."""

from __future__ import annotations

import re

from aiogram import Router
from aiogram.types import CallbackQuery

from bot.models import async_session
from bot.repositories import get_operation_desk_id
from bot.services import OperationService
from bot.services.desk_access import DeskAccess
from bot.utils import format_amount

router = Router(name="admin")

_REV_RE = re.compile(r"^op:rev:(\d+)$")


@router.callback_query(lambda c: c.data and c.data.startswith("op:rev:"))
async def cb_revert(callback: CallbackQuery) -> None:
    user = callback.from_user
    m = _REV_RE.match(callback.data or "")
    if not m or callback.message is None:
        await callback.answer()
        return

    operation_id = int(m.group(1))

    async with async_session() as session:
        desk_id = await get_operation_desk_id(session, operation_id)
        if desk_id is None:
            await callback.answer("Операция не найдена.", show_alert=True)
            return

        access = DeskAccess(session)
        place = await access.resolve_chat(callback.message.chat)
        desk = await access.repo.get(desk_id)
        # In a group only that group's own operations can be reverted, and people taken
        # off a members-only list lose the right to touch even their own ones.
        if (
            desk is None
            or place is None
            or (place.desk is not None and place.desk.id != desk_id)
            or not await access.can_record(user, desk)
        ):
            await callback.answer("У вас нет доступа.", show_alert=True)
            return

        try:
            _, revert_op, _ = await OperationService(session, desk_id).revert_operation(
                operation_id,
                reverted_by_telegram_id=user.id,
                reverted_by_username=user.username,
                reverted_by_full_name=user.full_name,
                is_admin_user=await access.is_desk_admin(user, desk_id),
            )
        except ValueError as e:
            await callback.answer(str(e), show_alert=True)
            return

        # In private chats buttons of several desks are mixed, so name the desk
        label = await access.label(desk) if place.kind == "private" else ""

    text = (
        f"{label}"
        f"↩️ Операция #{operation_id} откатана.\n"
        f"Создана обратная операция #{revert_op.operation_id}: "
        f"{format_amount(revert_op.amount)}"
    )
    await callback.message.answer(text)
    await callback.answer()
