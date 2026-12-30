"""The admin login: one password, a cookie the browser keeps, and what stays closed without it."""
from __future__ import annotations

import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from server import admin_auth, analytics, messages_db, news
from server import main as main_mod

KEY = "test-admin-key"
PAGES = ["/admin/", "/admin/ideas", "/admin/cards", "/admin/news", "/admin/stats"]
API = [("GET", "/admin/api/ideas"), ("PATCH", "/admin/api/ideas/1"), ("GET", "/admin/api/news"),
       ("POST", "/admin/api/news"), ("PUT", "/admin/api/news/1"), ("DELETE", "/admin/api/news/1"),
       ("GET", "/admin/api/cards"), ("PUT", "/admin/api/cards/upload"), ("POST", "/admin/api/cards/check"),
       ("POST", "/admin/api/cards/versions/1/check"), ("POST", "/admin/api/cards/publish")]


@pytest.fixture
def client(monkeypatch):
    """A browser that isn't logged in."""
    monkeypatch.setenv("EEK_ADMIN_STATS_KEY", KEY)
    monkeypatch.setattr(admin_auth, "_failures", {})
    analytics.init_analytics()
    conn = messages_db.get_conn()
    messages_db.ensure_tables(conn)
    news.ensure_table(conn)
    conn.close()
    return TestClient(main_mod.app, follow_redirects=False)


def log_in(client, password=KEY, **headers):
    return client.post("/admin/login", json={"password": password}, headers=headers)


def is_open(client) -> bool:
    return client.get("/admin/").status_code == 200


# ── Without a login ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", PAGES)
def test_pages_lead_to_the_login_and_back(client, path):
    res = client.get(path)
    assert (res.status_code, res.headers["location"]) == (303, f"/admin/login?next={path}")


@pytest.mark.parametrize("method,path", API)
def test_the_api_is_closed_and_the_browser_shows_no_password_window(client, method, path):
    res = client.request(method, path, json={})
    assert res.status_code == 401
    assert "www-authenticate" not in res.headers


def test_every_admin_route_is_covered_here(client):
    """A new page or API route has to be added to the lists above, or this fails."""
    public = {"/admin", "/admin/login", "/admin/logout"}
    routes = {(method, re.sub(r"\{\w+\}", "1", path)) for method, path in _routes(main_mod.app.routes)
              if path.startswith("/admin") and path not in public and method != "HEAD"}
    assert routes == {("GET", page) for page in PAGES} | set(API)


def _routes(routes, prefix=""):
    for route in routes:
        if getattr(route, "methods", None):
            yield from ((method, prefix + route.path) for method in route.methods)
        elif getattr(route, "original_router", None) is not None:   # an included router, in newer FastAPI versions
            yield from _routes(route.original_router.routes, prefix)


def test_address_without_the_slash_works(client):
    assert client.get("/admin").headers["location"] == "/admin/"


def test_the_old_ways_in_are_closed(client):
    """Basic Auth would let staging's nginx password count as a wrong admin password; a key in the URL would be
    written to the access logs."""
    assert client.get("/admin/stats", auth=("admin", KEY)).status_code == 303
    assert client.get("/admin/stats", params={"key": KEY}).status_code == 303


# ── Logging in ────────────────────────────────────────────────────────────────

def test_one_login_opens_everything(client):
    assert log_in(client).status_code == 204
    assert [client.get(path).status_code for path in PAGES] == [200] * len(PAGES)
    assert client.get("/admin/api/ideas").status_code == 200


def test_the_cookie_is_kept_for_a_month_and_out_of_reach(client):
    cookie = log_in(client, **{"x-forwarded-proto": "https"}).headers["set-cookie"]
    assert f"Max-Age={30 * 24 * 3600}" in cookie
    for attribute in ("HttpOnly", "Secure", "SameSite=lax", "Path=/admin"):
        assert attribute in cookie
    assert "Domain" not in cookie   # production's login never goes to staging or the other way round
    assert KEY not in cookie


@pytest.mark.parametrize("password", ["", "wrong", KEY + " ", "ő"])
def test_wrong_password(client, password):
    res = log_in(client, password)
    assert res.status_code == 401
    assert "set-cookie" not in res.headers
    assert not is_open(client)


def test_logging_out(client):
    log_in(client)
    assert client.post("/admin/logout").status_code == 204
    assert not is_open(client)


def test_session_expires_on_the_server_too(client, monkeypatch):
    log_in(client)
    cookie = client.cookies[admin_auth.COOKIE]
    later = admin_auth.time.time() + 30 * 24 * 3600 + 1
    monkeypatch.setattr(admin_auth.time, "time", lambda: later)
    client.cookies.clear()
    assert client.get("/admin/", headers={"cookie": f"{admin_auth.COOKIE}={cookie}"}).status_code == 303


def test_a_new_key_logs_every_browser_out(client, monkeypatch):
    log_in(client)
    monkeypatch.setenv("EEK_ADMIN_STATS_KEY", "another-key")
    assert not is_open(client)


@pytest.mark.parametrize("change", [
    lambda expires, signature: f"{int(expires) + 1}.{signature}",
    lambda expires, signature: f"{expires}.{'0' * 64}",
    lambda expires, signature: f"{expires}.",
    lambda expires, signature: expires,
    lambda expires, signature: "",
    lambda expires, signature: "x.y",
])
def test_a_forged_cookie_opens_nothing(client, change):
    log_in(client)
    forged = change(*client.cookies[admin_auth.COOKIE].split("."))
    client.cookies.clear()
    assert client.get("/admin/", headers={"cookie": f"{admin_auth.COOKIE}={forged}"}).status_code == 303


@pytest.mark.parametrize("configured", [None, ""])
def test_a_server_without_a_key_stays_closed(client, monkeypatch, configured):
    if configured is None:
        monkeypatch.delenv("EEK_ADMIN_STATS_KEY")
    else:
        monkeypatch.setenv("EEK_ADMIN_STATS_KEY", configured)
    assert log_in(client, "").status_code == 401
    cookie = f"9999999999.{admin_auth._signature('9999999999')}"   # what an attacker could compute with an empty key
    assert client.get("/admin/", headers={"cookie": f"{admin_auth.COOKIE}={cookie}"}).status_code == 303


# ── Guessing, and other sites ─────────────────────────────────────────────────

def test_too_many_wrong_passwords_lock_the_address_out(client, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(admin_auth.time, "monotonic", lambda: now[0])
    attacker, admin = {"x-real-ip": "203.0.113.5"}, {"x-real-ip": "203.0.113.6"}
    for _ in range(admin_auth.MAX_FAILURES):
        assert log_in(client, "wrong", **attacker).status_code == 401
    assert log_in(client, **attacker).status_code == 429
    assert log_in(client, **admin).status_code == 204
    now[0] += admin_auth.FAILURE_WINDOW + 1
    assert log_in(client, **attacker).status_code == 204
    assert admin_auth._failures == {}


@pytest.mark.parametrize("path", ["/admin/login", "/admin/logout"])
def test_another_site_cannot_log_the_browser_in_or_out(client, path):
    res = client.post(path, json={"password": KEY}, headers={"origin": "https://evil.example"})
    assert res.status_code == 403
    assert "set-cookie" not in res.headers


# ── The pages ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["/admin/login", "/admin/", "/admin/news", "/admin/ideas", "/admin/cards"])
def test_pages_are_complete_and_run_only_their_own_script(client, path):
    log_in(client)
    res, again = client.get(path), client.get(path)
    nonce = re.search(r"script-src 'nonce-([^']+)'", res.headers["content-security-policy"]).group(1)
    assert res.text.count(f'nonce="{nonce}"') == 2   # the style and the script
    assert nonce not in again.text
    assert res.headers["cache-control"] == "no-store"
    assert "async function request(" in res.text     # the shared script
    assert ".actions button{" in res.text            # the shared style
    assert not re.search(r"__[A-Z]+_?[A-Z]*__", res.text)


@pytest.mark.parametrize("path", ["/admin/ideas", "/admin/cards", "/admin/news", "/admin/stats"])
def test_every_page_has_the_buttons(client, path):
    log_in(client)
    text = client.get(path).text
    assert re.findall(r'<a href="(/admin/[a-z]*)"', text) == PAGES
    assert f'<a href="{path}" aria-current=page>' in text


def test_a_nickname_cannot_run_a_script_on_the_statistics_page(client):
    with sqlite3.connect(analytics.DB_PATH) as conn:
        conn.execute("INSERT INTO events (event_type, username) VALUES ('player_joined', '<script>x()</script>')")
    log_in(client)
    res = client.get("/admin/stats")
    assert "<script" not in res.text
    assert "&lt;script&gt;x()&lt;/script&gt;" in res.text
    assert "script-src" not in res.headers["content-security-policy"]
    assert "default-src 'none'" in res.headers["content-security-policy"]


def test_front_page_hides_the_admin_button_from_players(client):
    assert re.search(r'id="adminLink" href="/admin/" style="display:none"', client.get("/").text)
