"""/admin/cards: upload a new card_master.db, see what it changes, publish it, or go back to an earlier one."""
from __future__ import annotations

import asyncio
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from server import admin_pages, card_upload
from server.admin_auth import require_admin, require_same_origin

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)], include_in_schema=False)

# The page sends 512 KB pieces: nginx refuses request bodies over 1 MB.
MAX_PIECE = 1024 * 1024


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sha256: str


def _or_400(step: Callable, *args):
    try:
        return step(*args)
    except card_upload.Refused as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/cards", response_class=HTMLResponse)
def cards_page():
    return admin_pages.render("admin_cards.html")


@router.get("/api/cards")
def card_state():
    return card_upload.state()


@router.put("/api/cards/upload", dependencies=[Depends(require_same_origin)])
async def upload_piece(request: Request, offset: int):
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > MAX_PIECE:
            raise HTTPException(413, "Túl nagy darab")
    return {"size": await asyncio.to_thread(_or_400, card_upload.append, offset, bytes(data))}


@router.post("/api/cards/check", dependencies=[Depends(require_same_origin)])
def check_upload():
    return _or_400(card_upload.check)


@router.post("/api/cards/versions/{name}/check", dependencies=[Depends(require_same_origin)])
def check_version(name: str):
    return _or_400(card_upload.check_version, name)


@router.post("/api/cards/publish", dependencies=[Depends(require_same_origin)])
def publish(body: Publish):
    _or_400(card_upload.publish, body.sha256)
    return card_upload.state()
