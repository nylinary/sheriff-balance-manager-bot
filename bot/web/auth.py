"""Access to the web panel: sessions, login throttling, CSRF protection."""

from __future__ import annotations

import hmac
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from aiohttp import web

from bot.config import settings
from bot.web import sessions

COOKIE = "desk_session"
MIN_PASSWORD_LEN = 12

# Set on every request of a signed-in person
MY_SESSION = "my_session"
SESSIONS = "sessions"

_WINDOW_SECONDS = 300
_MAX_FAILURES_PER_IP = 5
_MAX_FAILURES_TOTAL = 50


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
    if not public:
        found = await sessions.resume(request.cookies.get(COOKIE), client_ip(request))
        if found is None:
            raise web.HTTPSeeOther("/login")
        request[MY_SESSION], request[SESSIONS] = found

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
