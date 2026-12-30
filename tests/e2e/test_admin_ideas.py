"""The admin page in a real browser: its script runs under the page's own security policy, a correction and an
approval reach the public voting page, and an idea with HTML in it stays plain text."""
from __future__ import annotations

import uuid

import pytest

from tests.e2e.conftest import ADMIN_KEY

expect = pytest.importorskip("playwright.sync_api").expect


def test_admin_corrects_and_approves_an_idea(browser, server_url):
    marker = uuid.uuid4().hex[:8]   # the server is shared by every e2e test
    ctx = browser.new_context(
        base_url=server_url, viewport={"width": 390, "height": 844},
        http_credentials={"username": "admin", "password": ADMIN_KEY, "origin": server_url},
    )
    errors = []
    try:
        page = ctx.new_page()
        page.set_default_timeout(10_000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        for text in (f"{marker} <img src=x onerror=alert(1)>", f"{marker} A      és a szomszéd"):
            assert ctx.request.post("/api/card-ideas", data={"card_type": "black", "text": text}).ok

        page.goto("/admin/ideas")
        cards = page.locator(".idea")
        newest = cards.nth(0)
        expect(newest.locator("textarea")).to_have_value(f"{marker} A      és a szomszéd")
        expect(cards.nth(1).locator("textarea")).to_have_value(f"{marker} <img src=x onerror=alert(1)>")
        expect(page.locator("img")).to_have_count(0)

        newest.locator(".blank").click()
        fixed = f"{marker} A ________ és a szomszéd"
        expect(newest.locator("textarea")).to_have_value(fixed)
        newest.locator(".pick").select_option("2")
        expect(newest.locator(".hint")).to_have_text("1 üres hely")
        newest.locator(".pick").select_option("1")
        expect(newest.locator(".hint")).to_be_hidden()
        newest.locator(".approve").click()
        expect(newest.locator(".status")).to_have_text("Elfogadott")
        expect(newest.locator(".approve")).to_be_hidden()

        page.reload()
        page.locator('[data-status="approved"]').click()
        expect(cards.nth(0).locator("textarea")).to_have_value(fixed)

        public = ctx.request.get("/api/card-ideas").json()
        assert [i["status"] for i in public if i["text"] == fixed] == ["approved"]
        assert errors == []
    finally:
        ctx.close()
