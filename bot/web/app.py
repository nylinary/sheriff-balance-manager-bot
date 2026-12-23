"""Web panel: desks, their groups, people and roles. Runs next to the bot."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import zoneinfo
from datetime import datetime
from pathlib import Path

from aiogram import Bot
from aiohttp import web
from jinja2 import Environment, FileSystemLoader
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from bot.config import CURRENCIES, CURRENCY_BY_CODE, settings
from bot.models import async_session
from bot.models.balance import Balance
from bot.models.desk import Desk, DeskRole
from bot.models.operation import Operation
from bot.repositories import BalanceRepo, DeskRepo, OperationRepo
from bot.utils import format_amount, format_unsigned
from bot.utils.time import now
from bot.web import auth, sessions
from bot.web.people import load_people
from bot.web.telegram import TelegramInfo

logger = logging.getLogger(__name__)

_HERE = Path(__file__).parent
_PAGE_SIZE = 30
_USERNAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")

BOT_KEY = web.AppKey("bot", Bot)
TG_KEY = web.AppKey("tg", TelegramInfo)
THROTTLE_KEY = web.AppKey("throttle", auth.LoginThrottle)

# Shown after redirects; only the code travels in the URL
NOTICES = {
    "saved": ("ok", "Сохранено."),
    "created": ("ok", "Касса создана. Теперь подключите к ней группу."),
    "deleted": ("ok", "Касса удалена."),
    "bad_name": ("bad", "Название: от 1 до 64 символов."),
    "name_taken": ("bad", "Касса с таким названием уже есть."),
    "bad_username": (
        "bad",
        "Не похоже на username. Нужен вид @ivan_petrov: латиница, цифры, _ .",
    ),
    "has_data": ("bad", "В кассе есть операции, удалить её нельзя."),
}


def _local(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    return dt.astimezone(zoneinfo.ZoneInfo(settings.timezone)).strftime(
        "%d.%m.%Y %H:%M"
    )


_env = Environment(
    loader=FileSystemLoader(_HERE / "templates"),
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)
_env.filters.update(
    money=format_unsigned,
    signed=format_amount,
    local=_local,
    currency=lambda op: (
        c.title if (c := CURRENCY_BY_CODE.get(op.currency_code)) else op.currency_title
    ),
)

routes = web.RouteTableDef()


def _render(
    request: web.Request, template: str, *, status: int = 200, **ctx
) -> web.Response:
    notice = NOTICES.get(request.query.get("n", ""))
    html = _env.get_template(template).render(
        notice=notice,
        currencies=CURRENCIES,
        path=request.path,
        session_count=len(request.get(auth.SESSIONS, [])),
        **ctx,
    )
    return web.Response(text=html, content_type="text/html", status=status)


def _redirect(path: str, notice: str = "saved") -> web.HTTPSeeOther:
    return web.HTTPSeeOther(f"{path}?n={notice}")


async def _desk_or_404(repo: DeskRepo, request: web.Request) -> Desk:
    # Ids beyond int4 would be a database error rather than a miss
    raw = request.match_info["desk_id"]
    desk = await repo.get(int(raw)) if len(raw) < 10 else None
    if desk is None:
        raise web.HTTPNotFound(text="Касса не найдена.")
    return desk


# ── Login ─────────────────────────────────────────────────────────


@routes.get("/healthz")
async def healthz(_: web.Request) -> web.Response:
    return web.Response(text="ok")


@routes.get("/login")
async def login_page(request: web.Request) -> web.Response:
    return _render(request, "login.html", error=None)


@routes.post("/login")
async def login(request: web.Request) -> web.Response:
    throttle = request.app[THROTTLE_KEY]
    ip = auth.client_ip(request)
    if throttle.blocked(ip):
        return _render(
            request,
            "login.html",
            status=429,
            error="Слишком много попыток. Подождите 5 минут.",
        )

    form = await request.post()
    if not auth.password_matches(str(form.get("password", ""))):
        throttle.failed(ip)
        logger.warning("Failed web panel login from %s", ip)
        return _render(request, "login.html", status=403, error="Неверный пароль.")

    token, session_id = await sessions.start(
        ip,
        request.headers.get("User-Agent", ""),
        request.cookies.get(auth.COOKIE),
    )
    logger.info("Web panel login from %s, session %s", ip, session_id)
    await sessions.alert_login(request.app[BOT_KEY], session_id)

    response = web.HTTPSeeOther("/")
    response.set_cookie(
        auth.COOKIE,
        token,
        max_age=int(sessions.LIFETIME.total_seconds()),
        httponly=True,
        secure=auth.is_https(request),
        samesite="Lax",
    )
    raise response


@routes.post("/logout")
async def logout(request: web.Request) -> web.Response:
    await sessions.end(request[auth.MY_SESSION].id)
    response = web.HTTPSeeOther("/login")
    response.del_cookie(auth.COOKIE)
    raise response


# ── Sessions ──────────────────────────────────────────────────────


@routes.get("/sessions")
async def sessions_page(request: web.Request) -> web.Response:
    return _render(
        request,
        "sessions.html",
        mine=request[auth.MY_SESSION],
        sessions=[(s, sessions.is_online(s)) for s in request[auth.SESSIONS]],
    )


@routes.get("/sessions/count")
async def sessions_count(request: web.Request) -> web.Response:
    """Polled by open pages; the request itself marks the session as online."""
    return web.json_response({"count": len(request[auth.SESSIONS])})


@routes.post("/sessions/end")
async def end_session(request: web.Request) -> web.Response:
    target = str((await request.post()).get("session", ""))
    mine = request[auth.MY_SESSION].id
    if target == "others":
        await sessions.end_others(mine)
    elif target.isascii() and target.isdigit() and len(target) < 10:
        await sessions.end(int(target))
    logger.info("Web panel session(s) ended by session %s: %s", mine, target[:20])
    raise _redirect("/sessions")


# ── Pages ─────────────────────────────────────────────────────────


@routes.get("/")
async def overview(request: web.Request) -> web.Response:
    tg = request.app[TG_KEY]
    midnight = now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with async_session() as session:
        desks = await DeskRepo(session).list_all()
        people = await load_people(session)
        balances: dict[int, dict[str, int]] = {d.id: {} for d in desks}
        rows = await session.execute(
            select(Balance.desk_id, Balance.currency_code, Balance.amount)
        )
        for desk_id, code, amount in rows.tuples():
            balances[desk_id][code] = amount
        rows = await session.execute(
            select(
                Operation.desk_id,
                func.count(Operation.id),
                func.count(Operation.id).filter(Operation.created_at >= midnight),
                func.max(Operation.created_at),
            ).group_by(Operation.desk_id)
        )
        stats = {r[0]: r[1:] for r in rows.tuples()}

    chats = await asyncio.gather(
        *(tg.chat(c) for d in desks for c in (d.work_chat_id, d.admin_chat_id))
    )
    cards = [
        {
            "desk": desk,
            "work": chats[i * 2],
            "admin": chats[i * 2 + 1],
            "balances": balances[desk.id],
            "stats": stats.get(desk.id, (0, 0, None)),
            "admins": [
                p for p in people if p.is_owner or p.roles.get(desk.id) == "admin"
            ],
            "staff": sum(
                p.belongs_to(desk.id)
                and not p.is_owner
                and p.roles.get(desk.id) != "admin"
                for p in people
            ),
        }
        for i, desk in enumerate(desks)
    ]
    return _render(request, "overview.html", cards=cards)


@routes.get("/people")
async def people_page(request: web.Request) -> web.Response:
    async with async_session() as session:
        desks = await DeskRepo(session).list_all()
        people = await load_people(session)
    return _render(request, "people.html", desks=desks, people=people)


@routes.get(r"/desks/{desk_id:\d+}")
async def desk_page(request: web.Request) -> web.Response:
    tg = request.app[TG_KEY]
    raw_page = request.query.get("page", "1")
    page = int(raw_page) if raw_page.isascii() and raw_page.isdigit() else 1
    user_filter = request.query.get("user") or None

    async with async_session() as session:
        desk = await _desk_or_404(DeskRepo(session), request)
        ops_repo = OperationRepo(session, desk.id)
        total = await ops_repo.count(user_filter)
        pages = max(1, math.ceil(total / _PAGE_SIZE))
        page = max(1, min(page, pages))
        operations = await ops_repo.get_page(page, _PAGE_SIZE, user_filter)
        balances = await BalanceRepo(session, desk.id).get_amounts()
        people = [
            p for p in await load_people(session) if p.is_owner or p.belongs_to(desk.id)
        ]

    work, admin, *statuses = await asyncio.gather(
        tg.chat(desk.work_chat_id),
        tg.chat(desk.admin_chat_id),
        *(
            tg.member_status(chat, p.telegram_id)
            for p in people
            for chat in (desk.work_chat_id, desk.admin_chat_id)
        ),
    )
    return _render(
        request,
        "desk.html",
        desk=desk,
        work=work,
        admin=admin,
        balances=balances,
        people=[
            (p, statuses[i * 2], statuses[i * 2 + 1]) for i, p in enumerate(people)
        ],
        unlisted=[p for p in people if not p.is_owner and desk.id not in p.roles],
        operations=operations,
        total=total,
        page=page,
        pages=pages,
        user_filter=user_filter,
    )


# ── Changes ───────────────────────────────────────────────────────


@routes.post("/desks")
async def create_desk(request: web.Request) -> web.Response:
    name = " ".join(str((await request.post()).get("name", "")).split())
    if not 1 <= len(name) <= 64:
        raise _redirect("/", "bad_name")
    async with async_session() as session:
        repo = DeskRepo(session)
        if await repo.get_by_name(name):
            raise _redirect("/", "name_taken")
        desk = await repo.create(name)
        await session.commit()
    logger.info("Web: desk %s created", desk.id)
    raise _redirect(f"/desks/{desk.id}", "created")


@routes.post(r"/desks/{desk_id:\d+}/settings")
async def desk_settings(request: web.Request) -> web.Response:
    """Rename, switch members-only mode, or detach a chat."""
    form = await request.post()
    async with async_session() as session:
        repo = DeskRepo(session)
        desk = await _desk_or_404(repo, request)
        page = f"/desks/{desk.id}"

        if "name" in form:
            name = " ".join(str(form["name"]).split())
            if not 1 <= len(name) <= 64:
                raise _redirect(page, "bad_name")
            same = await repo.get_by_name(name)
            if same is not None and same.id != desk.id:
                raise _redirect(page, "name_taken")
            desk.name = name
        if "members_only" in form:
            desk.members_only = form["members_only"] == "1"
        if form.get("detach") == "work":
            desk.work_chat_id = None
        elif form.get("detach") == "admin":
            desk.admin_chat_id = None
        await session.commit()
    logger.info("Web: desk %s settings changed: %s", desk.id, sorted(form))
    raise _redirect(page)


@routes.post(r"/desks/{desk_id:\d+}/delete")
async def delete_desk(request: web.Request) -> web.Response:
    async with async_session() as session:
        desk = await _desk_or_404(DeskRepo(session), request)
        if await OperationRepo(session, desk.id).count():
            raise _redirect(f"/desks/{desk.id}", "has_data")
        try:
            await session.delete(desk)
            await session.commit()
        except IntegrityError:  # an operation arrived in between
            raise _redirect(f"/desks/{desk.id}", "has_data") from None
    logger.info("Web: desk %s deleted", desk.id)
    raise _redirect("/", "deleted")


@routes.post(r"/desks/{desk_id:\d+}/role")
async def set_role(request: web.Request) -> web.Response:
    """Give a person a role in the desk, or take them off its list."""
    form = await request.post()
    person = str(form.get("person", ""))
    raw_role = str(form.get("role", ""))
    if raw_role not in ("", "admin", "employee"):
        raise web.HTTPBadRequest(text="Неизвестная роль.")
    role = DeskRole(raw_role) if raw_role else None

    async with async_session() as session:
        repo = DeskRepo(session)
        desk = await _desk_or_404(repo, request)
        back = "/people" if form.get("back") == "people" else f"/desks/{desk.id}"

        if re.fullmatch(r"id:[0-9]{1,18}", person):
            await repo.set_role(desk.id, role, telegram_id=int(person[3:]))
        else:
            username = person.removeprefix("u:").strip().lstrip("@")
            username = re.sub(r"^(https?://)?t\.me/", "", username)
            if not _USERNAME_RE.fullmatch(username):
                raise _redirect(back, "bad_username")
            await repo.set_role(desk.id, role, username=username)
        await session.commit()
    logger.info("Web: desk %s role of %s → %s", desk.id, person, raw_role or "none")
    raise _redirect(back)


@routes.post(r"/desks/{desk_id:\d+}/enlist")
async def enlist_active(request: web.Request) -> web.Response:
    """Put everybody who has ever recorded an operation here on the staff list."""
    async with async_session() as session:
        repo = DeskRepo(session)
        desk = await _desk_or_404(repo, request)
        for p in await load_people(session):
            if p.is_owner or desk.id in p.roles or desk.id not in p.activity:
                continue
            await repo.set_role(desk.id, DeskRole.employee, telegram_id=p.telegram_id)
        await session.commit()
    raise _redirect(f"/desks/{desk.id}")


# ── Startup ───────────────────────────────────────────────────────


def create_app(bot: Bot) -> web.Application:
    app = web.Application(middlewares=[auth.auth_middleware], client_max_size=64 * 1024)
    app[BOT_KEY] = bot
    app[TG_KEY] = TelegramInfo(bot)
    app[THROTTLE_KEY] = auth.LoginThrottle()
    app.add_routes(routes)
    app.router.add_static("/static/", _HERE / "static")
    return app


async def start_web(bot: Bot) -> web.AppRunner | None:
    """Start the panel. Its problems must never stop the bot itself."""
    if not settings.web_password:
        logger.info("Web panel is off: WEB_PASSWORD is not set.")
        return None
    if len(settings.web_password) < auth.MIN_PASSWORD_LEN:
        logger.error(
            "Web panel is off: WEB_PASSWORD is shorter than %s characters.",
            auth.MIN_PASSWORD_LEN,
        )
        return None
    if not settings.web_alert_ids:
        logger.warning("Nobody is told about web panel logins: set WEB_ALERT_IDS_RAW.")
    runner = web.AppRunner(create_app(bot), access_log=None)
    try:
        await sessions.drop_stale()
        await runner.setup()
        await web.TCPSite(runner, port=settings.port).start()
    except Exception:
        logger.exception("Web panel failed to start; the bot keeps working.")
        await runner.cleanup()
        return None
    logger.info("Web panel is listening on port %s", settings.port)
    return runner
