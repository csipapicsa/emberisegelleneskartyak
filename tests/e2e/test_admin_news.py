"""News in a real browser: added on the admin page, shown on the front page as plain text, corrected, deleted."""
from __future__ import annotations

import uuid

import pytest

expect = pytest.importorskip("playwright.sync_api").expect


def test_news_from_the_admin_page_to_the_front_page(admin_page, new_player):
    page = admin_page
    message = f"{uuid.uuid4().hex[:8]} <b>hír</b> <3"
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto("/admin/news")
    items = page.locator("#list .news")
    expect(items.first).to_be_visible()
    count = items.count()

    new = page.locator("#new")
    expect(new.locator(".save")).to_be_disabled()
    new.locator("input").fill("2099-01-02T09:00")
    new.locator("textarea").fill(message)
    new.locator(".save").click()
    expect(items).to_have_count(count + 1)
    expect(new.locator("textarea")).to_have_value("")
    expect(items.first.locator("textarea")).to_have_value(message)
    expect(items.first.locator(".save")).to_be_hidden()

    visitor = new_player("visitor")
    visitor.goto("/")
    top = visitor.locator("#newsList .news-item").first
    expect(top).to_have_text(f"2099.01.02. 09:00{message}")

    # A half-written item survives saving another one.
    new.locator("textarea").fill("félkész")
    items.first.locator("textarea").fill(message + " javítva")
    items.first.locator(".save").click()
    expect(items.first.locator(".save")).to_be_hidden()
    expect(new.locator("textarea")).to_have_value("félkész")
    visitor.reload()
    expect(top).to_contain_text("javítva")

    items.first.locator(".delete").click()
    expect(items).to_have_count(count)
    visitor.reload()
    expect(top).not_to_contain_text(message)
