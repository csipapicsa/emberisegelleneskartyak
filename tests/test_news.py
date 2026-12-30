"""The front page's news: the one-time fill, the public list, and /admin/news."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from server import admin_auth, messages_db, news
from server import main as main_mod

KEY = "test-admin-key"
AUTH = ("admin", KEY)
ITEM = {"date": "2030-01-02-09", "message": "Új hír"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("EEK_ADMIN_STATS_KEY", KEY)
    monkeypatch.setattr(admin_auth, "_failures", {})
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps([
        {"date": "2026-12-02-19", "message": "Újabb"},
        {"date": "2026-10-29-10", "message": "Azonos óra, később"},
        {"date": "2026-10-29-10", "message": "Azonos óra, előbb"},
    ]), encoding="utf-8")
    monkeypatch.setattr(news, "SEED", seed)
    start()
    return TestClient(main_mod.app)


def start() -> None:
    """What the app does with the news at every start."""
    conn = messages_db.get_conn()   # conftest points DB_PATH at the test's temp directory
    try:
        news.ensure_table(conn)
    finally:
        conn.close()


def messages(client) -> list[str]:
    return [item["message"] for item in client.get("/api/news").json()]


# ── The one-time fill ─────────────────────────────────────────────────────────

def test_first_start_fills_the_table_in_the_files_order(client):
    assert messages(client) == ["Újabb", "Azonos óra, később", "Azonos óra, előbb"]


def test_a_restart_brings_nothing_back(client):
    for item in client.get("/api/news").json():
        assert client.delete(f"/admin/api/news/{item['id']}", auth=AUTH).status_code == 200
    start()
    assert messages(client) == []


def test_a_broken_seed_file_leaves_no_half_made_table(client, tmp_path, monkeypatch):
    monkeypatch.setattr(messages_db, "DB_PATH", str(tmp_path / "other.db"))
    news.SEED.write_text('[{"date": "2026-01-01-10", "message": null}]')
    with pytest.raises(Exception, match="NOT NULL"):
        start()
    news.SEED.write_text('[{"date": "2026-01-01-10", "message": "Jó"}]')
    start()
    assert messages(client) == ["Jó"]


def test_the_real_seed_file_is_valid_and_newest_first():
    items = json.loads((news.Path(news.__file__).parent / "news_seed.json").read_text(encoding="utf-8"))
    assert len(items) == 31
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\d-\d\d", i["date"]) and i["message"].strip() for i in items)
    dates = [i["date"] for i in items]
    assert dates == sorted(dates, reverse=True)


def test_app_startup_creates_the_table(client, tmp_path, monkeypatch):
    monkeypatch.setattr(messages_db, "DB_PATH", str(tmp_path / "fresh.db"))
    monkeypatch.setenv("EEK_PRIVACY_HMAC_SECRET", "test-only-privacy-secret")
    monkeypatch.setenv("EEK_DISABLE_ROOM_CLEANUP", "1")  # its loop would spin with the instant asyncio.sleep
    with TestClient(main_mod.app) as started:
        assert len(messages(started)) == 3


# ── Protection ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("GET", "/admin/news"), ("POST", "/admin/api/news"), ("PUT", "/admin/api/news/1"), ("DELETE", "/admin/api/news/1"),
])
def test_editing_needs_the_admin_key(client, method, path):
    before = messages(client)
    assert client.request(method, path, json=ITEM).status_code == 401
    assert client.request(method, path, json=ITEM, auth=("admin", "wrong")).status_code == 401
    assert messages(client) == before


@pytest.mark.parametrize("method,path", [
    ("POST", "/admin/api/news"), ("PUT", "/admin/api/news/1"), ("DELETE", "/admin/api/news/1"),
])
def test_another_site_cannot_change_the_news(client, method, path):
    before = messages(client)
    res = client.request(method, path, json=ITEM, auth=AUTH, headers={"origin": "https://evil.example"})
    assert res.status_code == 403
    assert messages(client) == before


@pytest.mark.parametrize("path", ["/admin/news", "/admin/ideas"])
def test_admin_pages_are_complete_and_run_only_their_own_script(client, path):
    res = client.get(path, auth=AUTH)
    nonce = re.search(r"script-src 'nonce-([^']+)'", res.headers["content-security-policy"]).group(1)
    assert res.text.count(f'nonce="{nonce}"') == 2   # the style and the script
    assert "async function request(" in res.text     # the shared script
    assert ".actions button{" in res.text            # the shared style
    assert not re.search(r"__[A-Z]+_?[A-Z]*__", res.text)


# ── Editing ───────────────────────────────────────────────────────────────────

def test_added_item_is_public_at_once(client):
    res = client.post("/admin/api/news", json={**ITEM, "message": "  Új <3  "}, auth=AUTH)
    assert res.status_code == 200
    assert messages(client)[0] == "Új <3"
    assert res.json() == client.get("/api/news").json()


def test_older_date_goes_to_its_place(client):
    client.post("/admin/api/news", json={"date": "2026-11-12-12", "message": "Közte"}, auth=AUTH)
    assert messages(client)[:2] == ["Újabb", "Közte"]


def test_item_can_be_corrected_and_deleted(client):
    first, *rest = client.get("/api/news").json()
    client.put(f"/admin/api/news/{first['id']}", json={**ITEM, "message": "Javítva"}, auth=AUTH)
    assert client.get("/api/news").json() == [{"id": first["id"], "date": ITEM["date"], "message": "Javítva"}, *rest]
    client.delete(f"/admin/api/news/{first['id']}", auth=AUTH)
    assert client.get("/api/news").json() == rest


@pytest.mark.parametrize("bad", [
    {"message": "   "}, {"message": "x" * (news.MAX_LENGTH + 1)}, {"date": "2026-02-31-10"}, {"date": "2026-1-2-3"},
    {"date": "2026-01-02-24"}, {"date": "2026-01-02"}, {"date": "2026-01-02-10\n"}, {"id": 5},
])
def test_invalid_items_are_refused(client, bad):
    before = messages(client)
    assert client.post("/admin/api/news", json={**ITEM, **bad}, auth=AUTH).status_code == 422
    assert messages(client) == before


def test_unknown_item_is_404(client):
    assert client.put("/admin/api/news/999", json=ITEM, auth=AUTH).status_code == 404
    assert client.delete("/admin/api/news/999", auth=AUTH).status_code == 404
