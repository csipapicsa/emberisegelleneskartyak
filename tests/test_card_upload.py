"""/admin/cards: a new card_master.db is uploaded in pieces, checked, compared, published, and can be undone."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from scripts import backup_databases, make_sample_db
from server import admin_auth, admin_cards, card_upload, db, messages_db
from server import main as main_mod

KEY = "test-admin-key"


@pytest.fixture
def client(monkeypatch, tmp_path):
    """Logged in, with the sample cards live."""
    monkeypatch.setenv("EEK_ADMIN_STATS_KEY", KEY)
    monkeypatch.setattr(admin_auth, "_failures", {})
    live = tmp_path / "data" / "database" / "card_master.db"
    live.parent.mkdir(parents=True)
    make_sample_db.build(str(live))
    monkeypatch.setattr(db, "DB_PATH", str(live))
    conn = messages_db.get_conn()   # the lobby's pack list includes the community pack
    messages_db.ensure_tables(conn)
    conn.close()
    client = TestClient(main_mod.app)
    client.post("/admin/login", json={"password": KEY})
    return client


@pytest.fixture
def new_file(tmp_path):
    """A function that builds a changed copy of the sample database and returns its bytes."""
    def build(*statements: str) -> bytes:
        path = tmp_path / "new.db"
        path.unlink(missing_ok=True)
        make_sample_db.build(str(path))
        with sqlite3.connect(path) as conn:
            for statement in statements:
                conn.execute(statement)
        conn.close()
        return path.read_bytes()
    return build


def upload(client, data: bytes, piece=20_000):
    for offset in range(0, len(data), piece):
        res = client.put("/admin/api/cards/upload", params={"offset": offset}, content=data[offset:offset + piece])
        assert res.status_code == 200, res.text
    assert res.json() == {"size": len(data)}


def check(client, data: bytes):
    upload(client, data)
    return client.post("/admin/api/cards/check")


def publish(client, data: bytes):
    summary = check(client, data).json()
    return client.post("/admin/api/cards/publish", json={"sha256": summary["sha256"]})


def live_bytes() -> bytes:
    with open(db.DB_PATH, "rb") as f:
        return f.read()


def editions(client) -> dict[str, int]:
    return {e["name"]: e["white_count"] for e in client.get("/api/editions").json() if e["id"] > 0}


NEW_WHITE = "INSERT INTO cards (id, type, norm_key, hun_reviewed, validated) VALUES (5000, 'White', 'uj', 'Új lap', 1)"
IN_PACK_1 = "INSERT INTO card_editions (card_id, edition_id) VALUES (5000, 1)"


# ── The summary ───────────────────────────────────────────────────────────────

def test_the_same_file_changes_nothing(client):
    summary = check(client, live_bytes()).json()
    assert summary["packs"] == []
    assert [summary[k]["count"] for k in ("added", "changed", "removed")] == [0, 0, 0]


def test_summary_lists_what_changes_for_players(client, new_file):
    data = new_file(NEW_WHITE, IN_PACK_1,
                    "UPDATE cards SET hun_reviewed = 'Javított' WHERE id = 1",
                    "UPDATE cards SET skip = 1 WHERE id = 2")
    summary = check(client, data).json()
    assert summary["added"] == {"count": 1, "cards": [{"id": 5000, "type": "white", "text": "Új lap", "pick": 1}]}
    changed = summary["changed"]["cards"]
    assert [(c["id"], c["text"]) for c in changed] == [(1, "Javított")]
    assert changed[0]["before"]["text"] == make_sample_db.BASE_BLACK[0][0]
    assert [c["id"] for c in summary["removed"]["cards"]] == [2]
    (pack,) = summary["packs"]
    assert pack["name"] == "Minta alap"
    assert (pack["after"][0], pack["after"][1]) == (pack["before"][0] - 1, pack["before"][1] + 1)


def test_summary_shows_packs_that_appear_and_disappear(client, new_file):
    """Pack 2 gets an untranslated card, so it's no longer complete; pack 3's draft is finished."""
    data = new_file("INSERT INTO cards (id, type, norm_key, validated) VALUES (6000, 'White', 'x', 0)",
                    "INSERT INTO card_editions (card_id, edition_id) VALUES (6000, 2)",
                    "UPDATE cards SET hun_reviewed = 'Kész', validated = 1 WHERE validated = 0 AND id <> 6000")
    packs = {p["name"]: (p["before"], p["after"]) for p in check(client, data).json()["packs"]}
    assert packs["Minta kiegészítő"][1] is None
    assert packs["Minta félkész"][0] is None and packs["Minta félkész"][1] is not None


def test_checking_publishes_nothing(client, new_file):
    before = live_bytes()
    assert check(client, new_file(NEW_WHITE, IN_PACK_1)).status_code == 200
    assert live_bytes() == before


# ── Publishing ────────────────────────────────────────────────────────────────

def test_published_cards_are_in_the_game_at_once(client, new_file):
    before = editions(client)
    data = new_file(NEW_WHITE, IN_PACK_1)
    assert publish(client, data).status_code == 200
    assert live_bytes() == data
    assert editions(client)["Minta alap"] == before["Minta alap"] + 1
    assert [c["id"] for c in client.get("/api/cards/search", params={"q": "Új lap"}).json()] == [5000]
    assert client.get("/healthz").status_code == 200


def test_a_game_reading_the_old_file_is_not_disturbed(client, new_file):
    conn = db.get_conn()
    before = db.get_playable_cards(conn)
    publish(client, new_file("UPDATE cards SET hun_reviewed = 'Más' WHERE validated = 1"))
    assert db.get_playable_cards(conn) == before
    conn.close()


def test_only_the_file_that_was_shown_is_published(client, new_file):
    shown = check(client, new_file(NEW_WHITE, IN_PACK_1)).json()["sha256"]
    before = live_bytes()
    upload(client, new_file())   # another tab uploads something else in the meantime
    assert client.post("/admin/api/cards/publish", json={"sha256": shown}).status_code == 400
    assert live_bytes() == before


def test_publishing_twice_is_refused(client, new_file):
    summary = check(client, new_file()).json()
    assert client.post("/admin/api/cards/publish", json={"sha256": summary["sha256"]}).status_code == 200
    assert client.post("/admin/api/cards/publish", json={"sha256": summary["sha256"]}).status_code == 400


def test_a_good_upload_repairs_a_broken_live_file(client, new_file):
    with open(db.DB_PATH, "wb") as f:
        f.write(b"garbage")
    assert client.get("/healthz").status_code == 503
    assert publish(client, new_file()).status_code == 200
    assert client.get("/healthz").status_code == 200


# ── Going back ────────────────────────────────────────────────────────────────

def test_the_replaced_version_can_be_restored(client, new_file):
    original = live_bytes()
    state = publish(client, new_file(NEW_WHITE, IN_PACK_1)).json()
    (version,) = state["versions"]
    summary = client.post(f"/admin/api/cards/versions/{version['name']}/check").json()
    assert summary["removed"]["count"] == 1   # shown before it happens, like any other upload
    assert client.post("/admin/api/cards/publish", json={"sha256": summary["sha256"]}).status_code == 200
    assert live_bytes() == original


def test_only_the_last_versions_are_kept_and_the_backup_skips_them(client, new_file, monkeypatch):
    clock = iter(range(100))

    class Clock(card_upload.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 30, 12, 0, next(clock), tzinfo=tz)

    monkeypatch.setattr(card_upload, "datetime", Clock)
    for i in range(card_upload.KEEP + 2):
        state = publish(client, new_file(f"UPDATE cards SET hun_reviewed = 'Változat {i}' WHERE id = 1")).json()
    assert len(state["versions"]) == card_upload.KEEP
    assert state["versions"] == sorted(state["versions"], key=lambda v: v["until"], reverse=True)
    data_dir = card_upload._live().parent.parent
    assert backup_databases.sqlite_databases(data_dir) == [card_upload._live()]


@pytest.mark.parametrize("name", ["candidate", "nope.db", "20261230T120000Z-aaaaaaaa.db", "..%2F..%2Fmessages.db"])
def test_unknown_versions_are_refused(client, name):
    assert client.post(f"/admin/api/cards/versions/{name}/check").status_code in (400, 404, 405)


# ── Files the game can't use ──────────────────────────────────────────────────

@pytest.mark.parametrize("statements,why", [
    (["UPDATE cards SET validated = 0, hun_reviewed = NULL"], "teljes csomag"),
    (["DROP VIEW game_cards"], "nem tudja olvasni"),
    (["DROP VIEW edition_status"], "nem tudja olvasni"),
    (["UPDATE cards SET hun_reviewed = '  ' WHERE id = 1"], "Üres szövegű kártya (#1)"),
    (["UPDATE cards SET pick = 4 WHERE id = 1"], "pick"),
    (["UPDATE cards SET pick = 0 WHERE id = 1"], "pick"),
    (["UPDATE cards SET skip = 1 WHERE type = 'White'"], "fehér"),
    ([NEW_WHITE.replace("5000", "10000001"), IN_PACK_1.replace("5000", "10000001")], "azonosító"),
])
def test_unusable_databases_are_refused(client, new_file, statements, why):
    before = live_bytes()
    res = check(client, new_file(*statements))
    assert res.status_code == 400
    assert why in res.json()["detail"]
    assert live_bytes() == before
    assert not card_upload._candidate().exists()


def test_other_files_are_refused(client, new_file):
    assert "nem SQLite" in check(client, b"PK\x03\x04 not a database" * 10).json()["detail"]
    data = new_file()
    middle = len(data) // 2
    damaged = data[:middle] + b"\xff" * 8000 + data[middle + 8000:]
    assert check(client, damaged).status_code == 400
    assert check(client, data[: len(data) // 2]).status_code == 400   # cut off


def test_wal_mode_is_refused_because_changes_can_be_missing(client, tmp_path):
    path = tmp_path / "wal.db"
    make_sample_db.build(str(path))
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.close()
    assert "WAL" in check(client, path.read_bytes()).json()["detail"]


# ── The upload itself ─────────────────────────────────────────────────────────

def test_a_missing_piece_is_noticed(client, new_file):
    data = new_file()
    client.put("/admin/api/cards/upload", params={"offset": 0}, content=data[:1000])
    assert client.put("/admin/api/cards/upload", params={"offset": 2000}, content=b"x").status_code == 400


def test_a_new_upload_replaces_an_abandoned_one(client, new_file):
    client.put("/admin/api/cards/upload", params={"offset": 0}, content=b"abandoned" * 5000)
    assert check(client, new_file()).status_code == 200


def test_size_limits(client, monkeypatch):
    big = b"x" * (admin_cards.MAX_PIECE + 1)
    assert client.put("/admin/api/cards/upload", params={"offset": 0}, content=big).status_code == 413
    monkeypatch.setattr(card_upload, "MAX_BYTES", 1000)
    assert client.put("/admin/api/cards/upload", params={"offset": 0}, content=b"x" * 1001).status_code == 400


@pytest.mark.parametrize("method,path", [
    ("PUT", "/admin/api/cards/upload?offset=0"), ("POST", "/admin/api/cards/check"),
    ("POST", "/admin/api/cards/versions/x/check"), ("POST", "/admin/api/cards/publish"),
])
def test_another_site_cannot_do_any_of_it(client, method, path):
    res = client.request(method, path, json={"sha256": "x"}, headers={"origin": "https://evil.example"})
    assert res.status_code == 403
