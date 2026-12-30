"""/admin/ideas: moderate the players' card ideas (approve, reject, correct) in the live messages.db."""
from __future__ import annotations

import secrets
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from server import messages_db
from server.admin_auth import require_admin, require_same_origin

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)], include_in_schema=False)

_PAGE = Path(__file__).parent / "pages" / "admin_ideas.html"


class IdeaChange(BaseModel):
    """Only the fields that are sent change."""
    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected", "pending"] | None = None
    card_type: Literal["white", "black"] | None = None
    text: str | None = None
    number_of_white_cards: Annotated[int, Field(strict=True, ge=1, le=messages_db.MAX_WHITE_CARDS)] | None = None


@router.get("/ideas", response_class=HTMLResponse)
def ideas_page():
    # The page shows text that strangers wrote, next to a login that can change data. The page itself never
    # puts that text into HTML; the policy is the second line of defence: only this response's own script runs.
    nonce = secrets.token_urlsafe(16)
    policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
              "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return HTMLResponse(
        _PAGE.read_text(encoding="utf-8").replace("__NONCE__", nonce),
        headers={"Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.get("/api/ideas")
def list_ideas():
    conn = messages_db.get_conn()
    try:
        return messages_db.list_ideas_for_admin(conn)
    finally:
        conn.close()


@router.patch("/api/ideas/{idea_id}", dependencies=[Depends(require_same_origin)])
def change_idea(idea_id: int, change: IdeaChange):
    conn = messages_db.get_conn()
    try:
        idea = messages_db.update_card_idea(conn, idea_id, **change.model_dump(exclude_none=True))
    except messages_db.InvalidIdeaChange as exc:
        raise HTTPException(400, str(exc)) from None
    finally:
        conn.close()
    if idea is None:
        raise HTTPException(404, "Nincs ilyen ötlet")
    return idea
