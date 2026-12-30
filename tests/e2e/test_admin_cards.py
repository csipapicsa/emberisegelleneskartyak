"""Uploading a card database in a real browser: the summary, publishing, the lobby's pack list, and going back."""
from __future__ import annotations

import sqlite3

import pytest

from scripts import make_sample_db

expect = pytest.importorskip("playwright.sync_api").expect


def test_upload_publish_and_restore(admin_page, tmp_path):
    page = admin_page
    new = tmp_path / "card_master.db"
    make_sample_db.build(str(new))
    with sqlite3.connect(new) as conn:
        conn.execute("UPDATE editions SET hun_name = 'Böngészős csomag' WHERE id = 2")
        conn.execute("UPDATE cards SET hun_reviewed = '<b>Javított</b> kártya' WHERE id = 1")
        conn.execute("CREATE TABLE filler (x)")   # over 1 MB, so it takes several pieces like the real file
        conn.execute("INSERT INTO filler VALUES (randomblob(1500000))")
    conn.close()

    def pack_names() -> set[str]:
        return {e["name"] for e in page.context.request.get("/api/editions").json()}

    page.goto("/admin/cards")
    review = page.locator("#review")
    expect(page.locator("#live")).to_contain_text("csomag")
    assert "Böngészős csomag" not in pack_names()

    page.locator("#file").set_input_files(new)
    expect(review).to_contain_text("Böngészős csomag – új")
    expect(review).to_contain_text("Minta kiegészítő – eltűnik")
    review.locator("summary", has_text="Módosult: 1").click()
    expect(review).to_contain_text("<b>Javított</b> kártya")
    assert "Böngészős csomag" not in pack_names()   # nothing is live before the button

    page.locator("#publish").click()
    expect(review).to_be_hidden()
    assert "Böngészős csomag" in pack_names()

    page.locator("#versions button").first.click()
    expect(review).to_contain_text("Böngészős csomag – eltűnik")
    page.locator("#publish").click()
    expect(review).to_be_hidden()
    assert "Böngészős csomag" not in pack_names()
    expect(page.locator("#versions .row")).to_have_count(2)


def test_a_wrong_file_is_explained(admin_page, tmp_path):
    page = admin_page
    wrong = tmp_path / "photo.db"
    wrong.write_bytes(b"not a database")
    page.goto("/admin/cards")
    page.locator("#file").set_input_files(wrong)
    expect(page.locator("#error")).to_have_text("Ez nem SQLite-adatbázis")
    expect(page.locator("#review")).to_be_hidden()
    expect(page.locator("#file")).to_be_enabled()
    # The browser logs every 400 answer; that one line is expected here.
    assert ["400" in e for e in page.errors] == [True]
    page.errors.clear()
