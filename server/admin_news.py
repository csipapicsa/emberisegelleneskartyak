"""/admin/news: add, correct and delete the front page's news. Changes are live at once."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from server import admin_pages, messages_db, news
from server.admin_auth import require_admin, require_same_origin

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)], include_in_schema=False)


def _real_date(value: str) -> str:
    datetime.strptime(value, "%Y-%m-%d-%H")  # ValueError (a 422) for the 31st of February
    return value


class NewsItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The pattern keeps the zero padding, which strptime doesn't insist on and sorting needs.
    date: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}$"), AfterValidator(_real_date)]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=news.MAX_LENGTH)]


def _db() -> Iterator[sqlite3.Connection]:
    conn = messages_db.get_conn()
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(_db)]


@router.get("/news", response_class=HTMLResponse)
def news_page():
    return admin_pages.render("admin_news.html")


@router.get("/api/news")
def list_news(conn: Db):
    """The same list as the public /api/news. Under /admin/ so the page works on staging without its second
    password."""
    return news.list_news(conn)


# Every change answers with the new list.

@router.post("/api/news", dependencies=[Depends(require_same_origin)])
def add_news(item: NewsItem, conn: Db):
    news.add(conn, item.date, item.message)
    return news.list_news(conn)


@router.put("/api/news/{news_id}", dependencies=[Depends(require_same_origin)])
def change_news(news_id: int, item: NewsItem, conn: Db):
    if not news.update(conn, news_id, item.date, item.message):
        raise HTTPException(404, "Nincs ilyen hír")
    return news.list_news(conn)


@router.delete("/api/news/{news_id}", dependencies=[Depends(require_same_origin)])
def delete_news(news_id: int, conn: Db):
    if not news.delete(conn, news_id):
        raise HTTPException(404, "Nincs ilyen hír")
    return news.list_news(conn)
