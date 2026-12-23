"""Web panel: access control and role management."""

from __future__ import annotations

import pytest_asyncio
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.config import settings
from bot.models import DeskRole, async_session
from bot.repositories import DeskRepo
from bot.web import auth, create_app
from tests.conftest import ANNA, BORIS, WORK_1, WORK_2


@pytest_asyncio.fixture
async def anonymous(client, desks):
    app = create_app(client.bot)
    # the test server is reached by IP address, whose cookies are dropped by default
    async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as http:
        yield http


@pytest_asyncio.fixture
async def panel(anonymous):
    response = await anonymous.post("/login", data={"password": settings.web_password})
    assert response.status == 200 and response.url.path == "/"
    return anonymous


async def roles(desk) -> dict:
    async with async_session() as session:
        members = await DeskRepo(session).list_members(desk.id)
    return {m.telegram_id or m.username: m.role for m in members}


async def test_everything_requires_login(anonymous, desks):
    one, _ = desks
    for method, path in (
        ("GET", "/"),
        ("GET", "/people"),
        ("GET", f"/desks/{one.id}"),
        ("POST", "/desks"),
        ("POST", f"/desks/{one.id}/role"),
        ("POST", f"/desks/{one.id}/settings"),
        ("POST", f"/desks/{one.id}/delete"),
        ("POST", f"/desks/{one.id}/enlist"),
    ):
        r = await anonymous.request(method, path, allow_redirects=False)
        assert (r.status, r.headers["Location"]) == (303, "/login"), path
    for cookie in ("", "9999999999.bad", "x.y", "9999999999.ы", auth._sign("1")):
        assert not auth.valid_session(cookie)
    assert not auth.valid_session(f"1.{auth._sign('1')}")  # expired


async def test_password_guessing_is_throttled(anonymous):
    for _ in range(5):
        r = await anonymous.post("/login", data={"password": "nope"})
        assert r.status == 403
    r = await anonymous.post("/login", data={"password": settings.web_password})
    assert r.status == 429


async def test_foreign_site_cannot_submit_forms(panel, desks):
    one, _ = desks
    r = await panel.post(
        f"/desks/{one.id}/settings",
        data={"name": "x"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status == 403


async def test_pages_show_desks_separately_and_escape(panel, client, desks):
    one, two = desks
    await client.say(ANNA, WORK_1, "/руб 111 <script>alert(1)</script>")
    await client.say(BORIS, WORK_2, "/руб 222")

    page = await (await panel.get(f"/desks/{one.id}")).text()
    assert "+111" in page and "+222" not in page and "Boris" not in page
    assert "<script>alert" not in page and "Группа &lt;b&gt;" in page
    assert "+222" in await (await panel.get(f"/desks/{two.id}?page=zz")).text()
    for path in ("/", "/people"):
        body = await (await panel.get(path)).text()
        assert "Касса 1" in body and "Касса 2" in body
    assert (await panel.get("/desks/999")).status == 404
    assert (await panel.get("/desks/99999999999999")).status == 404


async def test_roles_from_the_panel_work_in_the_bot(panel, client, desks):
    one, two = desks
    url = f"/desks/{two.id}/role"
    await panel.post(url, data={"person": "@Anna", "role": "admin"})
    assert await roles(two) == {"anna": "admin"}
    assert "Касса 2" in (await client.say(ANNA, ANNA.id, "/дай")).texts()
    assert await roles(two) == {ANNA.id: "admin"} and await roles(one) == {}

    await panel.post(url, data={"person": f"id:{ANNA.id}", "role": "employee"})
    assert await roles(two) == {ANNA.id: "employee"}
    assert "нет доступа" in (await client.say(ANNA, ANNA.id, "/дай")).texts()
    await panel.post(url, data={"person": f"id:{ANNA.id}", "role": ""})
    assert await roles(two) == {}

    r = await panel.post(url, data={"person": "Иван", "role": "admin"})
    assert "Не похоже на username" in await r.text() and await roles(two) == {}
    assert (await panel.post(url, data={"person": "x", "role": "god"})).status == 400


async def test_members_only_switch_and_enlist(panel, client, desks):
    one, two = desks
    await client.say(ANNA, WORK_1, "/руб 5")
    await panel.post(f"/desks/{one.id}/settings", data={"members_only": "1"})
    assert "нет в списке" in (await client.say(ANNA, WORK_1, "/руб 5")).texts()
    await panel.post(f"/desks/{one.id}/enlist")
    assert await roles(one) == {ANNA.id: DeskRole.employee.value}
    assert await roles(two) == {}
    assert "Запомнил" in (await client.say(ANNA, WORK_1, "/руб 5")).texts()


async def test_desk_lifecycle(panel, client, desks):
    one, _ = desks
    r = await panel.post("/desks", data={"name": " касса  1 "})
    assert "уже есть" in await r.text()
    r = await panel.post("/desks", data={"name": "Третья"})
    path = r.url.path
    assert "Касса создана" in await r.text()
    r = await panel.post(f"{path}/settings", data={"name": "Новое имя"})
    assert "Новое имя" in await r.text()
    r = await panel.post(f"{path}/delete")
    assert r.url.path == "/" and "Новое имя" not in await r.text()

    await client.say(ANNA, WORK_1, "/руб 5")
    r = await panel.post(f"/desks/{one.id}/delete")
    assert "удалить её нельзя" in await r.text()
    await panel.post(f"/desks/{one.id}/settings", data={"detach": "work"})
    assert (await client.say(ANNA, WORK_1, "/руб 5")).calls == []
