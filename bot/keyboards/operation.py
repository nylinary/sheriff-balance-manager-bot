from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def operation_card_keyboard(
    operation_id: int,
    is_reverted: bool,
    *,
    desk_id: int,
) -> InlineKeyboardMarkup:
    buttons: list[InlineKeyboardButton] = []
    if not is_reverted:
        buttons.append(
            InlineKeyboardButton(
                text="🔄 Откатить", callback_data=f"op:rev:{operation_id}"
            )
        )
    buttons.append(
        InlineKeyboardButton(text="💰 Кошелек", callback_data=f"d:bal:{desk_id}")
    )
    return InlineKeyboardMarkup(inline_keyboard=[buttons])
