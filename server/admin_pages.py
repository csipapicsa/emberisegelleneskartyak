"""Render an /admin/ page: its HTML from server/pages/ with the shared style and script, under a policy that
lets only that script run."""
from __future__ import annotations

import secrets
from pathlib import Path

from fastapi.responses import HTMLResponse

_PAGES = Path(__file__).parent / "pages"


def _read(name: str) -> str:
    return (_PAGES / name).read_text(encoding="utf-8")


_MENU = (("/admin/", "Admin"), ("/admin/ideas", "Kártyaötletek"), ("/admin/cards", "Kártyacsomagok"),
         ("/admin/news", "Hírek"), ("/admin/stats", "Statisztika"))


def nav(current: str) -> str:
    """The buttons at the top of every admin page."""
    links = (f'<a href="{path}"{" aria-current=page" if path == current else ""}>{label}</a>' for path, label in _MENU)
    return f'<nav class="nav">{"".join(links)}</nav>'


def nav_css() -> str:
    return _read("nav.css")


def render(name: str) -> HTMLResponse:
    # These pages show text that strangers wrote, next to a login that can change data. The scripts never put
    # that text into HTML; the policy is the second line of defence.
    nonce = secrets.token_urlsafe(16)
    policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
              "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    path = "/admin/" + name.removeprefix("admin_").removesuffix(".html")
    html = (_read(name).replace("__ADMIN_CSS__", _read("admin.css") + nav_css())
            .replace("__ADMIN_JS__", _read("admin.js")).replace("__ADMIN_NAV__", nav(path)).replace("__NONCE__", nonce))
    return HTMLResponse(html, headers={
        "Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
    })
