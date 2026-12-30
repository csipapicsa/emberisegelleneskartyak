"""/admin/ideas: cross-site protection, and moderating card ideas in messages.db."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from server import admin_auth, messages_db
from server import main as main_mod

KEY = "test-admin-key"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("EEK_ADMIN_STATS_KEY", KEY)
    monkeypatch.setattr(admin_auth, "_failures", {})
    conn = messages_db.get_conn()   # conftest points DB_PATH at the test's temp directory
    messages_db.ensure_tables(conn)
    conn.close()
    client = TestClient(main_mod.app)
    client.post("/admin/login", json={"password": KEY})
    return client


def query(sql: str, *args) -> list:
    conn = messages_db.get_conn()
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def add_idea(card_type="black", text="Mi a baj?") -> int:
    conn = messages_db.get_conn()
    try:
        messages_db.save_card_idea(conn, card_type, text)
        return conn.execute("SELECT MAX(id) FROM card_ideas").fetchone()[0]
    finally:
        conn.close()


def patch(client, idea_id, change, **kwargs):
    return client.patch(f"/admin/api/ideas/{idea_id}", json=change, **kwargs)


def community_cards() -> tuple[list[dict], list[dict]]:
    conn = messages_db.get_conn()
    try:
        return messages_db.get_community_cards(conn)
    finally:
        conn.close()


# ── Cross-site requests ───────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [
    {"sec-fetch-site": "cross-site"},
    {"sec-fetch-site": "same-site"},   # another subdomain
    {"origin": "https://evil.example"},
    {"origin": "null"},
])
def test_another_site_cannot_change_an_idea(client, headers):
    idea = add_idea()
    assert patch(client, idea, {"status": "approved"}, headers=headers).status_code == 403
    assert community_cards() == ([], [])


def test_the_page_itself_can(client):
    headers = {"sec-fetch-site": "same-origin", "origin": "http://testserver"}
    assert patch(client, add_idea(), {"status": "approved"}, headers=headers).status_code == 200


# ── Changes ───────────────────────────────────────────────────────────────────

def test_list_is_newest_first_with_plain_text(client):
    first, second = add_idea(text="Régi"), add_idea(text='<b>"Új"</b>')
    ideas = client.get("/admin/api/ideas").json()
    assert [i["id"] for i in ideas] == [second, first]
    assert ideas[0]["text"] == '<b>"Új"</b>'
    assert ideas[0]["status"] == "pending"


def test_approved_idea_is_in_the_next_deck(client):
    idea = add_idea(text="Mi a baj?")
    assert patch(client, idea, {"status": "approved"}).json()["status"] == "approved"
    black, _ = community_cards()
    assert [c["text"] for c in black] == ["Mi a baj?"]
    assert tuple(query("SELECT approved, seen_by_admin FROM card_ideas")[0]) == (1, 1)


@pytest.mark.parametrize("status,flags", [("rejected", (0, 1)), ("pending", (0, 0))])
def test_approval_can_be_taken_back(client, status, flags):
    idea = add_idea()
    patch(client, idea, {"status": "approved"})
    assert patch(client, idea, {"status": status}).json()["status"] == status
    assert tuple(query("SELECT approved, seen_by_admin FROM card_ideas")[0]) == flags
    assert community_cards() == ([], [])


def test_text_and_pick_are_corrected_together_with_the_approval(client):
    idea = add_idea(text="A     és a     ")
    text = 'A ________ & a "________"'
    res = patch(client, idea, {"status": "approved", "text": text, "number_of_white_cards": 2})
    assert res.json()["text"] == text
    assert query("SELECT text FROM card_ideas")[0][0] == "A ________ &amp; a &quot;________&quot;"
    black, _ = community_cards()
    assert (black[0]["text"], black[0]["pick"]) == (text, 2)


def test_changing_to_white_resets_the_pick(client):
    idea = add_idea(text="dózsa lajos")
    patch(client, idea, {"number_of_white_cards": 3})
    res = patch(client, idea, {"card_type": "white", "status": "approved"}).json()
    assert (res["card_type"], res["number_of_white_cards"]) == ("white", 1)
    _, white = community_cards()
    assert [c["text"] for c in white] == ["dózsa lajos"]


@pytest.mark.parametrize("change", [
    {"text": "   "},
    {"text": "x" * 361},
    {"text": "x" * 281, "card_type": "white"},
])
def test_unusable_text_is_refused_and_nothing_changes(client, change):
    idea = add_idea()
    before = tuple(query("SELECT * FROM card_ideas")[0])
    assert patch(client, idea, {**change, "status": "approved"}).status_code == 400
    assert tuple(query("SELECT * FROM card_ideas")[0]) == before
    assert query("SELECT * FROM card_idea_changes") == []


def test_long_black_text_cannot_become_a_white_card(client):
    idea = add_idea(text="x" * 300)
    assert patch(client, idea, {"card_type": "white"}).status_code == 400


@pytest.mark.parametrize("change", [
    {"status": "deleted"}, {"card_type": "green"}, {"number_of_white_cards": 0}, {"number_of_white_cards": 4},
    {"number_of_white_cards": True}, {"like": 100}, {"id": 7},
])
def test_other_values_and_columns_are_refused(client, change):
    assert patch(client, add_idea(), change).status_code == 422


def test_unknown_idea_is_404(client):
    assert patch(client, 999, {"status": "approved"}).status_code == 404


def test_votes_survive_a_change(client):
    idea = add_idea()
    query('UPDATE card_ideas SET "like" = 4, dislike = 2')
    res = patch(client, idea, {"text": "Új szöveg"}).json()
    assert (res["likes"], res["dislikes"]) == (4, 2)


def test_every_change_is_recorded_with_the_old_values(client):
    idea = add_idea(text="Régi")
    patch(client, idea, {"text": "Új", "status": "approved"})
    patch(client, idea, {"text": "Új", "status": "approved"})   # nothing new: no second row
    rows = query("SELECT idea_id, before, after FROM card_idea_changes")
    assert len(rows) == 1
    assert rows[0]["idea_id"] == idea
    assert json.loads(rows[0]["before"]) == {"approved": 0, "seen_by_admin": 0, "text": "Régi"}
    assert json.loads(rows[0]["after"]) == {"approved": 1, "seen_by_admin": 1, "text": "Új"}
