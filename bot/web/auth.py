"""Password login for the web panel: signed cookie, throttling, CSRF protection."""

from __future__ import annotations

import hashlib
import hmac
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from aiohttp import web

from bot.config import settings

COOKIE = "desk_session"
SESSION_SECONDS = 7 * 24 * 3600
MIN_PASSWORD_LEN = 12

_WINDOW_SECONDS = 300
_MAX_FAILURES_PER_IP = 5
_MAX_FAILURES_TOTAL = 50


def _sign(payload: str) -> str:
    # Changing the password (or the bot token) logs everybody out
    key = hashlib.sha256(
        f"{settings.bot_token}\0{settings.web_password}".encode()
    ).digest()
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def make_session() -> str:
    expires = str(int(time.time()) + SESSION_SECONDS)
    return f"{expires}.{_sign(expires)}"


def valid_session(cookie: str | None) -> bool:
    expires, _, signature = (cookie or "").partition(".")
    if not (expires.isascii() and expires.isdigit() and signature.isascii()):
        return False
    return hmac.compare_digest(signature, _sign(expires)) and int(expires) > time.time()


def password_matches(password: str) -> bool:
    return hmac.compare_digest(password.encode(), settings.web_password.encode())


class LoginThrottle:
    def __init__(self) -> None:
        self._by_ip: dict[str, deque[float]] = defaultdict(deque)
        self._all: deque[float] = deque()

    @staticmethod
    def _recent(attempts: deque[float]) -> int:
        edge = time.monotonic() - _WINDOW_SECONDS
        while attempts and attempts[0] < edge:
            attempts.popleft()
        return len(attempts)

    def blocked(self, ip: str) -> bool:
        for known in [k for k, v in self._by_ip.items() if not self._recent(v)]:
            del self._by_ip[known]
        if self._recent(self._all) >= _MAX_FAILURES_TOTAL:
            return True
        return ip in self._by_ip and len(self._by_ip[ip]) >= _MAX_FAILURES_PER_IP

    def failed(self, ip: str) -> None:
        self._by_ip[ip].append(time.monotonic())
        self._all.append(time.monotonic())


def client_ip(request: web.Request) -> str:
    return request.headers.get("X-Real-IP") or request.remote or "?"


def is_https(request: web.Request) -> bool:
    return request.headers.get("X-Forwarded-Proto", request.scheme) == "https"


@web.middleware
async def auth_middleware(request: web.Request, handler):
    if request.method == "POST":
        # Forms are only accepted from the panel's own pages
        origin = request.headers.get("Origin")
        if origin is not None and urlsplit(origin).netloc != request.host:
            raise web.HTTPForbidden(text="Запрос с чужого сайта отклонён.")

    public = request.path in ("/login", "/healthz") or request.path.startswith(
        "/static/"
    )
    if not public and not valid_session(request.cookies.get(COOKIE)):
        raise web.HTTPSeeOther("/login")

    response = await handler(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
    )
    if not request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response
