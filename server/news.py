"""The front page's news, a table in messages.db (so it's in the daily backup). Edited at /admin/news.

A database without the table gets it filled once from news_seed.json. After that the file is never read again:
editing it changes nothing on a running site.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SEED = Path(__file__).parent / "news_seed.json"
MAX_LENGTH = 1000


def ensure_table(conn: sqlite3.Connection) -> None:
    """Create the table and fill it, in one transaction. Checking for the table, not for rows, keeps the news
    empty after the last item is deleted."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'news'").fetchone():
        return
    items = json.loads(SEED.read_text(encoding="utf-8"))
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        conn.execute("""
            CREATE TABLE news (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                date    TEXT NOT NULL,   -- YYYY-MM-DD-HH, Hungarian time; sorts as text
                message TEXT NOT NULL
            )
        """)
        conn.executemany("INSERT INTO news (date, message) VALUES (:date, :message)", reversed(items))


def list_news(conn: sqlite3.Connection) -> list[dict]:
    """Newest first."""
    return [dict(row) for row in conn.execute("SELECT id, date, message FROM news ORDER BY date DESC, id DESC")]


def add(conn: sqlite3.Connection, date: str, message: str) -> int:
    with conn:
        return conn.execute("INSERT INTO news (date, message) VALUES (?, ?)", (date, message)).lastrowid


def update(conn: sqlite3.Connection, news_id: int, date: str, message: str) -> bool:
    """False if there is no such item."""
    with conn:
        return conn.execute("UPDATE news SET date = ?, message = ? WHERE id = ?", (date, message, news_id)).rowcount == 1


def delete(conn: sqlite3.Connection, news_id: int) -> bool:
    """False if there is no such item."""
    with conn:
        return conn.execute("DELETE FROM news WHERE id = ?", (news_id,)).rowcount == 1
