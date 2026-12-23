"""Notify a desk's admins about its operations."""

from __future__ import annotations

import html
import logging
import zoneinfo
from datetime import datetime

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import CURRENCY_BY_CODE, settings
from bot.models.desk import Desk
from bot.models.operation import Operation
from bot.services.desk_access import DeskAccess
from bot.utils import format_amount

logger = logging.getLogger(__name__)


def _build_notification_text(
    operation: Operation, dt: datetime, desk_label: str = ""
) -> str:
    tz = zoneinfo.ZoneInfo(settings.timezone)
    local_dt = dt.astimezone(tz) if dt.tzinfo else dt
    date_str = local_dt.strftime("%d.%m.%Y %H:%M")

    cur = CURRENCY_BY_CODE.get(operation.currency_code)
    cur_emoji = cur.emoji if cur else ""
    cur_title = cur.title if cur else operation.currency_title

    user_display = operation.full_name or "—"
    if operation.username:
        user_display += f" (@{operation.username})"
    user_display = html.escape(user_display)

    text = (
        f"🔔 <b>Уведомление</b>\n"
        f"{html.escape(desk_label)}\n"
        f"📅 {date_str}\n"
        f"👤 {user_display}\n"
        f"{cur_emoji} {cur_title}: <b>{format_amount(operation.amount)}</b>"
    )
    if operation.comment:
        text += f"\n💬 {html.escape(operation.comment)}"
    return text


def _notification_keyboard(operation_id: int) -> InlineKeyboardMarkup:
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


async def notify_admins_about_operation(
    bot: Bot,
    operation: Operation,
    desk: Desk,
    session: AsyncSession,
    exclude_user_id: int | None = None,
    exclude_chat_id: int | None = None,
) -> None:
    """Send the notification to the desk's admins and to its admin chat only.

    exclude_user_id — skip this admin (e.g. if the admin made the operation themselves).
    exclude_chat_id — skip this chat (e.g. if the operation was made in the admin chat).
    """
    access = DeskAccess(session)
    text = _build_notification_text(
        operation, operation.created_at, await access.label(desk)
    )
    kb = _notification_keyboard(operation.operation_id)

    recipients = await access.notification_recipients(desk.id)
    recipients.discard(exclude_user_id)  # type: ignore[arg-type]
    if desk.admin_chat_id and desk.admin_chat_id != exclude_chat_id:
        recipients.add(desk.admin_chat_id)

    for chat_id in recipients:
        try:
            await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)
        except Exception as e:
            logger.debug("Could not send notification to %s: %s", chat_id, e)
