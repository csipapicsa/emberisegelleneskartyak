"""Login and request checks shared by every /admin/ page.

The key travels as the HTTP Basic Auth password, in the Authorization header. A query parameter (?key=...)
would be written to the nginx and uvicorn access logs and the browser history; headers are not. Any username
is accepted.
"""
from __future__ import annotations

import hmac
import os
import time
from collections import deque
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from server.privacy import client_ip

ADMIN_KEY_ENV = "EEK_ADMIN_STATS_KEY"

# Wrong passwords per IP address, in memory only. A locked-out address is refused even with the right key,
# otherwise the lock wouldn't slow down guessing.
MAX_FAILURES = 10
FAILURE_WINDOW = 15 * 60
_failures: dict[str, deque] = {}

_basic = HTTPBasic(auto_error=False)


def _key_ok(key: str) -> bool:
    """True if `key` matches the configured admin key.

    Fails closed: with no key configured the admin pages are never served, so a server missing the env file
    can't be opened with an empty password.
    """
    expected = os.environ.get(ADMIN_KEY_ENV, "")
    return bool(expected) and hmac.compare_digest(key.encode(), expected.encode())


def _drop_old_failures(now: float) -> None:
    for ip, times in list(_failures.items()):
        while times and now - times[0] > FAILURE_WINDOW:
            times.popleft()
        if not times:
            del _failures[ip]


async def require_admin(
    request: Request, credentials: Annotated[HTTPBasicCredentials | None, Depends(_basic)]
) -> None:
    """Async on purpose: it runs on the event loop, so the failure counts need no lock."""
    ask_for_login = HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": 'Basic realm="Admin"'})
    if credentials is None:  # a browser's first request, before it asks for the password: not a failed attempt
        raise ask_for_login
    now = time.monotonic()
    _drop_old_failures(now)
    ip = client_ip(request) or "unknown"
    if len(_failures.get(ip, ())) >= MAX_FAILURES:
        raise HTTPException(429, "Túl sok hibás próbálkozás. Próbáld újra 15 perc múlva.")
    if not _key_ok(credentials.password):
        _failures.setdefault(ip, deque()).append(now)
        raise ask_for_login


async def require_same_origin(request: Request) -> None:
    """Refuse a change that another website started (CSRF).

    Browsers attach saved Basic Auth credentials to requests from any site, so the login alone doesn't prove
    that the admin page sent the request. A client that isn't a browser sends neither header, and it has no
    saved login to abuse.
    """
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if (site and site != "same-origin") or (origin and urlsplit(origin).netloc != request.headers.get("host")):
        raise HTTPException(403, "Más oldalról érkező kérés.")
