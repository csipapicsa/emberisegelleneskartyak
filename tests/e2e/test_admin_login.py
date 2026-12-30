"""Logging in once: the button on the front page, the way back to the page that asked, and logging out."""
from __future__ import annotations

import pytest

from tests.e2e.conftest import ADMIN_KEY

expect = pytest.importorskip("playwright.sync_api").expect


def test_login_shows_the_button_and_logout_hides_it(new_player, server_url):
    page = new_player("admin")
    button = page.locator("#adminLink")
    page.goto("/")
    expect(page.locator("#newsList .news-item").first).to_be_attached()   # the page's script ran
    expect(button).to_be_hidden()

    page.goto("/admin/news")
    page.locator("[name=password]").fill("wrong")
    page.locator("button").click()
    expect(page.locator("#error")).to_have_text("Hibás jelszó")
    page.locator("[name=password]").fill(ADMIN_KEY)
    page.locator("button").click()
    expect(page).to_have_url(f"{server_url}/admin/news")
    expect(page.locator("#list .news").first).to_be_visible()

    page.goto("/")
    button.click()
    expect(page).to_have_url(f"{server_url}/admin/")
    page.locator("#logout").click()
    expect(page).to_have_url(f"{server_url}/admin/login")
    page.goto("/")
    expect(page.locator("#newsList .news-item").first).to_be_attached()
    expect(button).to_be_hidden()


def test_login_never_leads_to_another_site(new_player, server_url):
    page = new_player("admin")
    page.goto("/admin/login?next=https://evil.example/admin/")
    page.locator("[name=password]").fill(ADMIN_KEY)
    page.locator("button").click()
    expect(page).to_have_url(f"{server_url}/admin/")
