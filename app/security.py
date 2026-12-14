"""Sessione cookie firmata, CSRF sui POST, rate limit del login, header di sicurezza."""

from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict

from fastapi import HTTPException, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE = "panel_session"
CSRF_HEADER = "x-csrf-token"
CSRF_FIELD = "csrf_token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class LoginRequired(Exception):
    pass


def _serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret, salt="kingwin-panel")


def new_session() -> dict[str, object]:
    return {"auth": False, "csrf": secrets.token_urlsafe(32)}


def sign_session(secret: str, data: dict[str, object]) -> str:
    return _serializer(secret).dumps(data)


def unsign_session(secret: str, value: str, max_age: int) -> dict[str, object] | None:
    try:
        data = _serializer(secret).loads(value, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    return data if isinstance(data, dict) else None


def get_session(request: Request) -> dict[str, object]:
    # La SessionCookieMiddleware mette la sessione (valida o appena creata) nello scope.
    session = request.scope.get("panel_session")
    if isinstance(session, dict) and isinstance(session.get("csrf"), str):
        return session
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        settings = request.app.state.settings
        data = unsign_session(settings.session_secret, raw, settings.session_max_age_s)
        if data and isinstance(data.get("csrf"), str):
            return data
    return new_session()


class SessionCookieMiddleware:
    """Garantisce che ogni richiesta abbia una sessione valida con token CSRF:
    se il cookie manca o è scaduto ne crea una e la rimanda come cookie firmato."""

    def __init__(self, app) -> None:  # type: ignore[no-untyped-def]
        self.app = app

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        settings = request.app.state.settings
        raw = request.cookies.get(SESSION_COOKIE)
        session = (
            unsign_session(settings.session_secret, raw, settings.session_max_age_s)
            if raw
            else None
        )
        is_new = not (isinstance(session, dict) and isinstance(session.get("csrf"), str))
        if is_new:
            session = new_session()
        scope["panel_session"] = session

        async def send_wrapper(message):  # type: ignore[no-untyped-def]
            if message["type"] == "http.response.start" and is_new:
                cookie = (
                    f"{SESSION_COOKIE}={sign_session(settings.session_secret, session)}; Path=/; "
                    f"HttpOnly; SameSite=Lax; Max-Age={settings.session_max_age_s}"
                )
                if settings.is_prod:
                    cookie += "; Secure"
                headers = [*message.get("headers", []), (b"set-cookie", cookie.encode())]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


async def require_login(request: Request) -> dict[str, object]:
    session = get_session(request)
    if not session.get("auth"):
        raise LoginRequired
    return session


async def verify_csrf(request: Request) -> None:
    if request.method not in UNSAFE_METHODS:
        return
    expected = get_session(request).get("csrf")
    sent = request.headers.get(CSRF_HEADER)
    if not sent:
        ctype = request.headers.get("content-type", "")
        if ctype.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            form = await request.form()
            value = form.get(CSRF_FIELD)
            sent = value if isinstance(value, str) else None
    if not expected or not sent or not hmac.compare_digest(str(expected), str(sent)):
        raise HTTPException(status_code=403, detail="Sessione scaduta o richiesta non valida")


class LoginRateLimiter:
    """In memoria: bastano poche entry (un solo worker uvicorn)."""

    def __init__(self, max_attempts: int = 5, window_s: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_s = window_s
        self._hits: dict[str, list[float]] = defaultdict(list)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = [t for t in self._hits[key] if now - t < self.window_s]
        self._hits[key] = hits
        if len(hits) >= self.max_attempts:
            return False
        hits.append(now)
        return True


def build_csp() -> str:
    return "; ".join(
        [
            "default-src 'self'",
            "img-src 'self' data:",
            "script-src 'self'",
            "style-src 'self'",
            "connect-src 'self'",
            "font-src 'self'",
            "manifest-src 'self'",
            "worker-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    )


class SecurityHeadersMiddleware:
    def __init__(self, app, *, csp: str, hsts: bool) -> None:  # type: ignore[no-untyped-def]
        self.app = app
        self.headers = [
            (b"content-security-policy", csp.encode()),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"no-referrer"),
            (b"x-frame-options", b"DENY"),
        ]
        if hsts:
            self.headers.append(
                (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
            )

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):  # type: ignore[no-untyped-def]
            if message["type"] == "http.response.start":
                message["headers"] = [*self.headers, *message.get("headers", [])]
            await send(message)

        await self.app(scope, receive, send_with_headers)
