"""Replace the live card database (database/card_master.db) with an uploaded version, safely.

upload (in pieces) -> check -> publish. The check runs the game's own queries on the uploaded file and compares
it with the live one, so a file the game can't use never gets published: /healthz fails without a playable pack,
and the container would be restarted over and over. Publishing is one atomic rename; the app opens the card
database per request, so new games use the new cards without a restart, and running games keep theirs.

The replaced versions stay in database/versions/ (the last KEEP). Going back to one takes the same path: it
becomes the candidate, is checked and compared, and then published.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from server import db, edition_display
from server.messages_db import COMMUNITY_ID_OFFSET, MAX_WHITE_CARDS

MAX_BYTES = 50 * 1024 * 1024
KEEP = 5
EXAMPLES = 200  # cards listed per kind of change; the counts are always complete

_VERSION = re.compile(r"^(\d{8}T\d{6}Z)-([0-9a-f]{8})\.db$")
_lock = threading.Lock()  # one process, a few threads: one step at a time


class Refused(ValueError):
    """Why the step can't be done, in the admin's words."""


def _live() -> Path:
    return Path(db.DB_PATH)


def _folder() -> Path:
    # A subfolder: the daily backup takes every database/*.db, and these are copies.
    return _live().parent / "versions"


def _candidate() -> Path:
    return _folder() / "candidate"


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def append(offset: int, data: bytes) -> int:
    """Add a piece at `offset` and return the size so far. Offset 0 starts a new upload."""
    with _lock:
        path = _candidate()
        path.parent.mkdir(exist_ok=True)
        size = path.stat().st_size if offset and path.exists() else 0
        if offset != size:
            raise Refused("A feltöltés megszakadt. Kezdd újra.")
        if size + len(data) > MAX_BYTES:
            path.unlink(missing_ok=True)
            raise Refused(f"Túl nagy fájl (legfeljebb {MAX_BYTES // 1024 // 1024} MB)")
        with open(path, "ab" if offset else "wb") as f:
            f.write(data)
        return size + len(data)


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA trusted_schema = OFF")
    return conn


def _contents(conn: sqlite3.Connection) -> dict:
    """What players get from this file: the packs in the lobby and the cards in them."""
    packs = {edition_display.label_for(e["name"]): (e["black_count"], e["white_count"]) for e in db.get_editions(conn)}
    cards = {c["id"]: (c["type"], c["text"], c["pick"]) for c in db.get_playable_cards(conn)}
    return {"packs": packs, "cards": cards}


def _verify(path: Path) -> dict:
    """The file's contents, or Refused if the game couldn't use it."""
    with open(path, "rb") as f:
        header = f.read(20)
    if header[:16] != b"SQLite format 3\0":
        raise Refused("Ez nem SQLite-adatbázis")
    if header[18:20] != b"\x01\x01":
        # Recent changes can still be in a separate -wal file that wasn't uploaded.
        raise Refused("A fájl WAL módban van, hiányozhatnak belőle módosítások. Futtasd rajta: "
                      "PRAGMA journal_mode=DELETE;")
    conn = None
    try:
        conn = _open(path)
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Refused("Sérült adatbázis")
        contents = _contents(conn)
        for edition in db.get_editions(conn):
            db.get_cards_for_edition(conn, edition["id"])
            db.get_edition_name(conn, edition["id"])
    except sqlite3.Error as exc:
        raise Refused(f"A játék nem tudja olvasni: {exc}") from None
    finally:
        if conn is not None:
            conn.close()

    if not contents["packs"]:
        raise Refused("Nincs benne egyetlen teljes csomag sem")
    if {kind for kind, _, _ in contents["cards"].values()} != {"Black", "White"}:
        raise Refused("Fekete és fehér kártya is kell bele")
    for card_id, (_, text, pick) in contents["cards"].items():
        if not isinstance(text, str) or not text.strip():
            raise Refused(f"Üres szövegű kártya (#{card_id})")
        if pick not in range(1, MAX_WHITE_CARDS + 1):
            raise Refused(f"Hibás pick érték (#{card_id}): {pick}")
        if not 0 < card_id < COMMUNITY_ID_OFFSET:
            raise Refused(f"Hibás kártyaazonosító: {card_id}")
    return contents


def _live_contents() -> dict:
    """The live file's contents; empty if it's missing or broken, so that a good upload can repair it."""
    try:
        conn = _open(_live())
        try:
            return _contents(conn)
        finally:
            conn.close()
    except sqlite3.Error:
        return {"packs": {}, "cards": {}}


def _summary() -> dict:
    """Check the candidate and compare it with the live file. A bad candidate is deleted."""
    path = _candidate()
    if not path.exists():
        raise Refused("Nincs feltöltött fájl")
    try:
        new = _verify(path)
    except Refused:
        path.unlink()
        raise
    old = _live_contents()

    def card(card_id: int, source: dict) -> dict:
        kind, text, pick = source["cards"][card_id]
        return {"id": card_id, "type": kind.lower(), "text": text, "pick": pick}

    added = sorted(new["cards"].keys() - old["cards"].keys())
    removed = sorted(old["cards"].keys() - new["cards"].keys())
    changed = sorted(i for i in new["cards"].keys() & old["cards"].keys() if new["cards"][i] != old["cards"][i])
    names = [*new["packs"], *(name for name in old["packs"] if name not in new["packs"])]
    return {
        "sha256": _sha256(path),
        "cards": len(new["cards"]),
        "added": {"count": len(added), "cards": [card(i, new) for i in added[:EXAMPLES]]},
        "changed": {"count": len(changed),
                    "cards": [card(i, new) | {"before": card(i, old)} for i in changed[:EXAMPLES]]},
        "removed": {"count": len(removed), "cards": [card(i, old) for i in removed[:EXAMPLES]]},
        "packs": [{"name": name, "before": old["packs"].get(name), "after": new["packs"].get(name)}
                  for name in names if old["packs"].get(name) != new["packs"].get(name)],
    }


def check() -> dict:
    with _lock:
        return _summary()


def check_version(name: str) -> dict:
    """Make a replaced version the candidate, to go back to it."""
    with _lock:
        if not _VERSION.match(name) or not (_folder() / name).is_file():
            raise Refused("Nincs ilyen verzió")
        shutil.copyfile(_folder() / name, _candidate())
        return _summary()


def publish(sha256: str) -> None:
    """Make the candidate live. The hash ties it to the summary the admin saw."""
    with _lock:
        path, live = _candidate(), _live()
        if not path.exists() or _sha256(path) != sha256:
            raise Refused("Közben másik fájl érkezett. Töltsd fel újra.")
        _verify(path)
        with open(path, "rb+") as f:
            os.fsync(f.fileno())
        now = datetime.now(UTC)
        if live.exists():
            kept = _folder() / f"{now:%Y%m%dT%H%M%SZ}-{_sha256(live)[:8]}.db"
            shutil.copyfile(live, kept)
        os.utime(path)
        os.replace(path, live)
        for old in _version_files()[KEEP:]:
            old.unlink()


def _version_files() -> list[Path]:
    """Newest first."""
    folder = _folder()
    return sorted((p for p in folder.iterdir() if _VERSION.match(p.name)), reverse=True) if folder.is_dir() else []


def state() -> dict:
    live = _live()
    contents = _live_contents()
    return {
        "live": {
            "fingerprint": _sha256(live)[:8] if live.exists() else None,
            "since": datetime.fromtimestamp(live.stat().st_mtime, UTC).isoformat() if live.exists() else None,
            "cards": len(contents["cards"]),
            "packs": len(contents["packs"]),
        },
        "versions": [
            {"name": p.name, "fingerprint": m[2],
             "until": datetime.strptime(m[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()}
            for p in _version_files() if (m := _VERSION.match(p.name))
        ],
    }
