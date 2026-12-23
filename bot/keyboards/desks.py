from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.models.desk import Desk

# Callback data is limited to 64 bytes, hence the short codes.
ACTION_BALANCE = "bal"
ACTION_HISTORY = "hist"
ACTION_EXPORT = "xls"
ACTION_MENU = "menu"


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def desk_picker_keyboard(
    desks: list[Desk], action: str, arg: str | None = None
) -> InlineKeyboardMarkup:
    suffix = f":{arg}" if arg else ""
    rows = [[_button(f"🏦 {d.name}", f"d:{action}:{d.id}{suffix}")] for d in desks]
    if action == ACTION_BALANCE:
        rows.append([_button("📊 Все кассы", "d:all")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def desk_menu_keyboard(desk_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("💰 Баланс", f"d:{ACTION_BALANCE}:{desk_id}"),
                _button("📋 История", f"d:{ACTION_HISTORY}:{desk_id}"),
            ],
            [_button("📄 Выгрузка", f"d:{ACTION_EXPORT}:{desk_id}")],
        ]
    )


def record_desk_keyboard(
    desks: list[Desk], currency_code: str, amount: int
) -> InlineKeyboardMarkup:
    """Ask which desk an operation sent in a private chat belongs to."""
    rows = [
        [_button(f"🏦 {d.name}", f"op:new:{d.id}:{currency_code}:{amount}")]
        for d in desks
    ]
    rows.append([_button("✖️ Отмена", "op:new:cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def attach_chat_keyboard(desks: list[Desk], kind: str) -> InlineKeyboardMarkup:
    """Choose the desk a group becomes the work or admin chat of."""
    rows = [[_button(f"🏦 {d.name}", f"c:{kind}:{d.id}")] for d in desks]
    if kind == "work":
        rows.append([_button("➕ Новая касса", "c:work:new")])
    rows.append([_button("✖️ Отмена", "c:cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
