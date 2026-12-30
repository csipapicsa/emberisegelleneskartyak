"""Login, session and request checks shared by every /admin/ page.

The admin key is typed once on /admin/login. The browser then holds a cookie for SESSION_DAYS: an expiry time
signed with the key, so the server stores nothing, and changing the key logs every browser out.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from collections import deque
from urllib.parse import quote, urlsplit

from fastapi import HTTPException, Request, Response

from server.privacy import client_ip

ADMIN_KEY_ENV = "EEK_ADMIN_STATS_KEY"
COOKIE = "eek_admin"
SESSION_DAYS = 30

# Wrong passwords per IP address, in memory only. A locked-out address is refused even with the right key,
# otherwise the lock wouldn't slow down guessing.
MAX_FAILURES = 10
FAILURE_WINDOW = 15 * 60
_failures: dict[str, deque] = {}


def _key() -> bytes:
    """Empty when no key is configured; every check then fails, so a server missing the env file stays closed."""
    return os.environ.get(ADMIN_KEY_ENV, "").encode()


def _signature(expires: str) -> str:
    return hmac.new(_key(), f"admin-session:{expires}".encode(), hashlib.sha256).hexdigest()


def _session_ok(cookie: str) -> bool:
    expires, _, signature = cookie.partition(".")
    return (bool(_key()) and hmac.compare_digest(signature.encode(), _signature(expires).encode())
            and int(expires) > time.time())


def _drop_old_failures(now: float) -> None:
    for ip, times in list(_failures.items()):
        while times and now - times[0] > FAILURE_WINDOW:
            times.popleft()
        if not times:
            del _failures[ip]


async def log_in(request: Request, response: Response, password: str) -> None:
    """Set the session cookie, or raise. Async on purpose: it runs on the event loop, so the failure counts
    need no lock."""
    now = time.monotonic()
    _drop_old_failures(now)
    ip = client_ip(request) or "unknown"
    if len(_failures.get(ip, ())) >= MAX_FAILURES:
        raise HTTPException(429, "Túl sok hibás próbálkozás. Próbáld újra 15 perc múlva.")
    if not _key() or not hmac.compare_digest(password.encode(), _key()):
        _failures.setdefault(ip, deque()).append(now)
        raise HTTPException(401, "Hibás jelszó")
    expires = str(int(time.time()) + SESSION_DAYS * 24 * 3600)
    response.set_cookie(
        COOKIE, f"{expires}.{_signature(expires)}", max_age=SESSION_DAYS * 24 * 3600, path="/admin",
        httponly=True, samesite="lax", secure=request.headers.get("x-forwarded-proto") == "https",
    )


def log_out(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/admin")


async def require_admin(request: Request) -> None:
    """Pages send a visitor without a session to the login page; the API answers 401."""
    if _session_ok(request.cookies.get(COOKIE, "")):
        return
    path = request.url.path
    if path.startswith("/admin/api/"):
        raise HTTPException(401, "Lejárt a belépésed. Lépj be egy másik lapon, aztán próbáld újra.")
    raise HTTPException(303, headers={"Location": f"/admin/login?next={quote(path)}", "Cache-Control": "no-store"})


async def require_same_origin(request: Request) -> None:
    """Refuse a change that another website started (CSRF).

    Browsers can attach the session to requests from other sites, so the session alone doesn't prove that an
    admin page sent the request. A client that isn't a browser sends neither header, and it has no session to
    abuse.
    """
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if (site and site != "same-origin") or (origin and urlsplit(origin).netloc != request.headers.get("host")):
        raise HTTPException(403, "Más oldalról érkező kérés.")
