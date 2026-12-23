"""Desks must never see or change each other's data."""

from __future__ import annotations

import asyncio
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from bot.models import Desk, DeskRole, Operation, async_session
from bot.repositories import DeskRepo
from tests.conftest import (
    ADMIN_1,
    ADMIN_2,
    ANNA,
    BORIS,
    OWNER,
    WORK_1,
    WORK_2,
    User,
    balance,
    operations,
)


async def grant(desk: Desk, role: DeskRole | None, **who) -> None:
    async with async_session() as session:
        await DeskRepo(session).set_role(desk.id, role, **who)
        await session.commit()


async def test_operations_land_in_the_desk_of_their_chat(client, desks):
    one, two = desks
    await client.say(ANNA, WORK_1, "/руб 1000 первая")
    await client.say(BORIS, WORK_2, "/руб -70 вторая")

    assert [o.amount for o in await operations(one)] == [1000]
    assert [o.amount for o in await operations(two)] == [-70]
    assert (await balance(one), await balance(two)) == (1000, -70)


async def test_unregistered_group_is_ignored(client, desks):
    reply = await client.say(OWNER, -999, "/руб 1000")
    assert reply.calls == []


async def test_work_chat_never_shows_balance(client, desks):
    reply = await client.say(OWNER, WORK_1, "/руб 1000")
    assert "Запомнил" in reply.texts(WORK_1)
    assert "Баланс" not in reply.texts(WORK_1)
    for command in ("/дай", "/история", "/выгрузка", "/касса"):
        assert (await client.say(OWNER, WORK_1, command)).calls == []


async def test_notifications_stay_within_the_desk(client, desks):
    _, two = desks
    await grant(two, DeskRole.admin, telegram_id=BORIS.id)
    first = await client.say(ANNA, WORK_1, "/руб 5")
    second = await client.say(ANNA, WORK_2, "/руб 6")
    assert first.chats == {WORK_1, ADMIN_1, OWNER.id}
    assert second.chats == {WORK_2, ADMIN_2, OWNER.id, BORIS.id}
    assert "🏦 Касса 2" in second.texts(BORIS.id)


async def test_admin_chat_shows_only_its_desk(client, desks):
    await client.say(ANNA, WORK_1, "/руб 111")
    await client.say(ANNA, WORK_2, "/руб 222")

    wallet = (await client.say(OWNER, ADMIN_2, "/дай")).texts()
    assert "222" in wallet and "111" not in wallet and "Касса 2" in wallet

    labels = " ".join((await client.say(OWNER, ADMIN_1, "/история")).buttons())
    assert "+111" in labels and "+222" not in labels

    doc = (await client.say(OWNER, ADMIN_2, "/выгрузка")).documents[0].document
    sheet = load_workbook(io.BytesIO(doc.data)).active
    assert [r[5].value for r in sheet.iter_rows(min_row=2)] == [222]
    assert doc.filename.startswith("Касса_2_operations_")


async def test_desk_admin_has_no_power_in_another_desk(client, desks):
    one, two = desks
    await grant(two, DeskRole.admin, username="@Boris")
    await client.say(ANNA, WORK_1, "/руб 111")
    foreign = (await operations(one))[0].operation_id

    # his own desk works, without any picker because it is the only one
    assert "Касса 2" in (await client.say(BORIS, BORIS.id, "/дай")).texts()

    assert (await client.say(BORIS, ADMIN_1, "/дай")).calls == []
    assert (await client.say(BORIS, ADMIN_1, "/руб 1")).calls == []
    for data in (
        f"d:bal:{one.id}",
        f"d:hist:{one.id}",
        f"d:xls:{one.id}",
        f"d:menu:{one.id}",
        f"h:p:d{one.id}:1:all",
        "h:p:1:all",
        f"h:goto:d{one.id}:all",
        f"h:op:{foreign}",
        f"op:rev:{foreign}",
        "w:show",
    ):
        reply = await client.press(BORIS, BORIS.id, data)
        assert reply.alert, data
        assert reply.texts() == "", data
    reply = await client.press(
        BORIS, BORIS.id, f"op:new:{one.id}:rub:5", reply_to="/руб 5"
    )
    assert reply.alert
    assert "111" not in (await client.press(BORIS, BORIS.id, "d:all")).texts()
    assert await balance(one) == 111


async def test_buttons_of_one_desk_do_not_work_in_chats_of_another(client, desks):
    """Even the owner cannot reveal desk 1 inside desk 2's groups."""
    one, _ = desks
    await client.say(ANNA, WORK_1, "/руб 111")
    op = (await operations(one))[0].operation_id
    for chat in (ADMIN_2, WORK_2, -999):
        for data in (f"d:bal:{one.id}", f"h:op:{op}", f"op:rev:{op}", "d:all"):
            reply = await client.press(OWNER, chat, data)
            assert reply.alert and not reply.texts(), (chat, data)
    assert await balance(one) == 111


async def test_operation_card_is_closed_to_staff(client, desks):
    one, _ = desks
    await client.say(ANNA, WORK_1, "/руб 111")
    op = (await operations(one))[0].operation_id
    for chat in (WORK_1, ADMIN_1):
        assert (await client.press(ANNA, chat, f"h:op:{op}")).alert
    assert "+111" in (await client.press(OWNER, ADMIN_1, f"h:op:{op}")).texts()


async def test_revert_rights_and_result(client, desks):
    one, two = desks
    await client.say(ANNA, WORK_1, "/руб 100")
    await client.say(ANNA, WORK_1, "/руб 7")
    await client.say(ANNA, WORK_2, "/руб 100")
    first, second = [o.operation_id for o in await operations(one)]

    assert (await client.press(BORIS, WORK_1, f"op:rev:{first}")).alert
    assert "откатана" in (await client.press(ANNA, WORK_1, f"op:rev:{first}")).texts()
    assert (await client.press(OWNER, ADMIN_1, f"op:rev:{first}")).alert
    await client.press(OWNER, OWNER.id, f"op:rev:{second}")
    assert (await balance(one), await balance(two)) == (0, 100)


async def test_private_operation_asks_for_the_desk(client, desks):
    one, two = desks
    ask = await client.say(OWNER, OWNER.id, "/руб -5 000 такси")
    assert "В какую кассу" in ask.texts()
    assert await operations(one) == await operations(two) == []

    data = ask.buttons()["🏦 Касса 2"]
    done = await client.press(OWNER, OWNER.id, data, reply_to="/руб -5 000 такси")
    assert "Касса 2" in done.texts(OWNER.id) and "такси" in done.texts(OWNER.id)
    assert (await balance(one), await balance(two)) == (0, -5000)

    # the command was edited after the question: do not record something else
    reply = await client.press(OWNER, OWNER.id, data, reply_to="/руб -9 000")
    assert reply.alert and await balance(two) == -5000


async def test_double_tap_records_once(client, desks):
    _, two = desks
    event = client.press_event(OWNER, OWNER.id, f"op:new:{two.id}:rub:5", "/руб 5")
    await asyncio.gather(*(client.feed(callback_query=event) for _ in range(5)))
    assert await balance(two) == 5


async def test_simultaneous_operations_and_reverts_are_not_lost(client, desks):
    one, two = desks
    await asyncio.gather(
        *(client.say(ANNA, WORK_1, "/руб 1") for _ in range(20)),
        *(client.say(BORIS, WORK_2, "/руб 10") for _ in range(20)),
    )
    assert (await balance(one), await balance(two)) == (20, 200)
    op = (await operations(one))[0].operation_id
    await asyncio.gather(
        *(client.press(ANNA, WORK_1, f"op:rev:{op}") for _ in range(5))
    )
    assert await balance(one) == 19


async def test_picker_and_summary_in_private(client, desks):
    await client.say(ANNA, WORK_1, "/руб 111")
    await client.say(ANNA, WORK_2, "/руб 222")
    picker = (await client.say(OWNER, OWNER.id, "/дай")).buttons()
    two_only = (await client.press(OWNER, OWNER.id, picker["🏦 Касса 2"])).texts()
    assert "222" in two_only and "111" not in two_only
    both = (await client.press(OWNER, OWNER.id, picker["📊 Все кассы"])).texts()
    assert "111" in both and "222" in both

    history = (await client.say(OWNER, OWNER.id, "/история @anna")).buttons()
    found = await client.press(OWNER, OWNER.id, history["🏦 Касса 1"])
    assert any("+111" in b for b in found.buttons())
    assert not any("+222" in b for b in found.buttons())


async def test_history_pages_and_goto(client, desks):
    one, _ = desks
    for i in range(1, 8):
        await client.say(ANNA, WORK_1, f"/руб {i}")
        await client.say(ANNA, WORK_2, f"/руб 90{i}")
    nav = (await client.say(OWNER, ADMIN_1, "/история")).buttons()
    page2 = (await client.press(OWNER, ADMIN_1, nav["➡️"])).buttons()
    assert "2/2" in page2 and not any("+90" in b for b in page2)
    # a button sent before desks existed opens the original desk
    old = (await client.press(OWNER, OWNER.id, "h:p:2:all")).buttons()
    assert old == page2

    await client.press(OWNER, ADMIN_1, nav["1/2"])
    assert "2/2" in (await client.say(OWNER, ADMIN_1, "2")).buttons()


async def test_strange_history_filter_does_not_break_buttons(client, desks):
    reply = await client.say(OWNER, OWNER.id, "/история Иван Петрович Длиннофамильный")
    found = await client.press(OWNER, OWNER.id, reply.buttons()["🏦 Касса 1"])
    assert "не найдены" in found.texts()


async def test_members_only_desk(client, desks):
    _, two = desks
    async with async_session() as session:
        (await DeskRepo(session).get(two.id)).members_only = True
        await session.commit()

    assert "нет в списке" in (await client.say(ANNA, WORK_2, "/руб 5")).texts()
    assert "Запомнил" in (await client.say(ANNA, WORK_1, "/руб 5")).texts()
    assert "Запомнил" in (await client.say(OWNER, WORK_2, "/руб 5")).texts()

    await grant(two, DeskRole.employee, username="anna")
    assert "Запомнил" in (await client.say(ANNA, WORK_2, "/руб 5")).texts()
    mine = (await operations(two))[-1].operation_id
    await grant(two, None, telegram_id=ANNA.id)
    assert (await client.press(ANNA, WORK_2, f"op:rev:{mine}")).alert


async def test_released_username_does_not_inherit_the_role(client, desks):
    one, _ = desks
    await grant(one, DeskRole.admin, username="boris")  # unknown to the bot yet
    assert "Баланс" in (await client.say(BORIS, BORIS.id, "/дай")).texts()
    thief = User(id=666, is_bot=False, first_name="X", username="boris")
    assert "нет доступа" in (await client.say(thief, thief.id, "/дай")).texts()
    renamed = BORIS.model_copy(update={"username": "other"})
    assert "Баланс" in (await client.say(renamed, BORIS.id, "/дай")).texts()


async def test_connecting_a_new_group_never_replaces_a_desk(client, desks):
    one, two = desks
    ask = await client.say(OWNER, -300, "/сотрудники", title="Третья")
    assert set(ask.buttons()) == {"➕ Новая касса", "✖️ Отмена"}
    assert (await client.press(ANNA, -300, "c:work:new")).alert
    assert (await client.press(OWNER, -300, f"c:work:{one.id}")).alert

    await client.press(OWNER, -300, "c:work:new", title="Третья")
    ask = await client.say(OWNER, -301, "/админы")
    assert set(ask.buttons()) == {"🏦 Третья", "✖️ Отмена"}
    await client.press(OWNER, -301, ask.buttons()["🏦 Третья"])

    async with async_session() as session:
        rows = (await session.execute(select(Desk).order_by(Desk.id))).scalars().all()
    assert [(d.work_chat_id, d.admin_chat_id) for d in rows] == [
        (WORK_1, ADMIN_1),
        (WORK_2, ADMIN_2),
        (-300, -301),
    ]
    assert "уже" in (await client.say(OWNER, WORK_1, "/админы")).texts()
    assert (await client.say(ANNA, -400, "/сотрудники")).calls == []


async def test_group_upgrade_keeps_the_desk(client, desks):
    _, two = desks
    await client.feed(
        message=client.message(OWNER, WORK_2, None, migrate_to_chat_id=-1002)
    )
    await client.say(ANNA, -1002, "/руб 5")
    assert await balance(two) == 5


async def test_single_desk_looks_the_same_as_before(client, db):
    async with async_session() as session:
        desk = await DeskRepo(session).create("Касса 1")
        desk.work_chat_id, desk.admin_chat_id = WORK_1, ADMIN_1
        await session.commit()
    said = await client.say(OWNER, OWNER.id, "/руб 5")
    assert said.texts(OWNER.id).startswith("✅ Запомнил. +5\n🇷🇺 Баланс: +5 руб")
    assert said.texts(ADMIN_1).startswith("🔔 <b>Уведомление</b>\n\n📅")
    assert (await client.say(OWNER, OWNER.id, "/дай")).texts().startswith("💰 Баланс:")


async def test_database_refuses_an_operation_without_a_desk(desks):
    async with async_session() as session:
        session.add(
            Operation(
                operation_id=1,
                telegram_user_id=1,
                chat_id=1,
                chat_type="group",
                currency_code="rub",
                currency_title="Руб",
                currency_command="руб",
                amount=1,
                operation_type="income",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
