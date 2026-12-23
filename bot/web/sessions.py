"""Sessions of the web panel: who is signed in, from where, and login alerts."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import logging
import re
import secrets
import zoneinfo
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from sqlalchemy import delete, func, or_, select

from bot.config import settings
from bot.models import async_session
from bot.models.web_session import WebSession
from bot.utils.time import now

logger = logging.getLogger(__name__)

LIFETIME = timedelta(days=7)
# An open page reports itself every 30 s, but browsers slow background tabs to 1 min
ONLINE_WINDOW = timedelta(seconds=150)
_SEEN_PRECISION = timedelta(seconds=20)
_ALERT_RETRY_SECONDS = (2, 10, 30)

_BROWSERS = (
    ("YaBrowser", "Яндекс Браузер"),
    ("Edg", "Edge"),
    ("OPR", "Opera"),
    ("Firefox", "Firefox"),
    ("FxiOS", "Firefox"),
    ("CriOS", "Chrome"),
    ("Chrome", "Chrome"),
    ("Safari", "Safari"),
)
_SYSTEMS = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Mac OS X", "macOS"),
    ("Linux", "Linux"),
)


def describe_device(user_agent: str) -> str:
    def find(options: tuple[tuple[str, str], ...]) -> str | None:
        return next((title for mark, title in options if mark in user_agent), None)

    known = [part for part in (find(_BROWSERS), find(_SYSTEMS)) if part]
    if known:
        return ", ".join(known)
    # Not a browser: show the program's own name, e.g. curl/8.7.1
    name = re.sub(r"[^\w./ -]", "", user_agent)[:40].strip()
    return name or "неизвестное устройство"


def _key() -> bytes:
    # Changing the password (or the bot token) logs everybody out
    return hashlib.sha256(
        f"{settings.bot_token}\0{settings.web_password}".encode()
    ).digest()


def _password_tag() -> str:
    return hmac.new(_key(), b"tag", hashlib.sha256).hexdigest()[:16]


def _hash(token: str) -> str:
    return hmac.new(_key(), token.encode(), hashlib.sha256).hexdigest()


def is_online(session: WebSession) -> bool:
    return datetime.now(timezone.utc) - session.last_seen_at < ONLINE_WINDOW


async def drop_stale() -> None:
    """Forget sessions that can no longer be used."""
    async with async_session() as db:
        await db.execute(
            delete(WebSession).where(
                or_(
                    WebSession.password_tag != _password_tag(),
                    WebSession.created_at < func.now() - LIFETIME,
                )
            )
        )
        await db.commit()


async def active() -> list[WebSession]:
    """Every session that can open the panel right now, most recently seen first."""
    async with async_session() as db:
        stmt = (
            select(WebSession)
            .where(
                WebSession.password_tag == _password_tag(),
                WebSession.created_at >= func.now() - LIFETIME,
            )
            .order_by(WebSession.last_seen_at.desc())
        )
        return list((await db.execute(stmt)).scalars().all())


async def start(ip: str, user_agent: str, old_token: str | None) -> tuple[str, int]:
    """Open a session; returns its cookie value and id.

    A repeated login in the same browser replaces its session instead of adding one.
    """
    await drop_stale()
    token = secrets.token_urlsafe(32)
    async with async_session() as db:
        if old_token:
            await db.execute(
                delete(WebSession).where(WebSession.token_hash == _hash(old_token))
            )
        session = WebSession(
            token_hash=_hash(token),
            password_tag=_password_tag(),
            ip=ip[:64],
            device=describe_device(user_agent),
        )
        db.add(session)
        await db.commit()
        return token, session.id


async def resume(token: str | None, ip: str) -> tuple[WebSession, list] | None:
    """The session of this cookie plus all active ones, or None if not signed in."""
    if not token:
        return None
    wanted = _hash(token)
    sessions = await active()
    mine = next(
        (s for s in sessions if hmac.compare_digest(s.token_hash, wanted)), None
    )
    if mine is None:
        return None
    seen_ago = datetime.now(timezone.utc) - mine.last_seen_at
    if seen_ago > _SEEN_PRECISION or mine.ip != ip[:64]:
        async with async_session() as db:
            row = await db.get(WebSession, mine.id)
            if row is None:  # ended a moment ago
                return None
            row.last_seen_at = mine.last_seen_at = datetime.now(timezone.utc)
            row.ip = mine.ip = ip[:64]
            await db.commit()
    return mine, sessions


async def end(session_id: int) -> None:
    async with async_session() as db:
        await db.execute(delete(WebSession).where(WebSession.id == session_id))
        await db.commit()


async def end_others(session_id: int) -> None:
    async with async_session() as db:
        await db.execute(delete(WebSession).where(WebSession.id != session_id))
        await db.commit()


# ── Alerts ────────────────────────────────────────────────────────

_tasks: set[asyncio.Task] = set()


def _alert_text(sessions: list[WebSession], new_id: int) -> str:
    new = next(s for s in sessions if s.id == new_id)
    others = [s for s in sessions if s.id != new_id]
    head = (
        f"🚨 <b>В веб-панели теперь сессий: {len(sessions)}</b>"
        if others
        else "🔐 <b>Вход в веб-панель</b>"
    )
    lines = [
        head,
        "",
        f"Новый вход: {now().strftime('%d.%m.%Y %H:%M')}",
        f"Устройство: {html.escape(new.device)}",
        f"IP: <code>{html.escape(new.ip)}</code>",
    ]
    if others:
        tz = zoneinfo.ZoneInfo(settings.timezone)
        lines += ["", "Уже были открыты:"]
        lines += [
            f"• {html.escape(s.device)}, {html.escape(s.ip)}, "
            f"активность {s.last_seen_at.astimezone(tz).strftime('%d.%m %H:%M')}"
            for s in others[:10]
        ]
    lines += [
        "",
        "Если это не вы: смените WEB_PASSWORD на Railway, это закроет все сессии.",
    ]
    return "\n".join(lines)


async def _send(bot: Bot, chat_id: int, text: str) -> None:
    for delay in (*_ALERT_RETRY_SECONDS, None):
        try:
            await bot.send_message(chat_id, text, parse_mode="HTML")
            return
        except Exception as e:
            if delay is None:
                logger.error("Login alert to %s was not delivered: %s", chat_id, e)
                return
            await asyncio.sleep(delay)


async def alert_login(bot: Bot, new_id: int) -> None:
    """Tell WEB_ALERT_IDS_RAW about a login without delaying the login itself."""
    sessions = await active()
    if not any(s.id == new_id for s in sessions):
        return
    text = _alert_text(sessions, new_id)
    for chat_id in settings.web_alert_ids:
        task = asyncio.create_task(_send(bot, chat_id, text))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
