"""/admin/ideas: moderate the players' card ideas (approve, reject, correct) in the live messages.db."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from server import admin_pages, messages_db
from server.admin_auth import require_admin, require_same_origin

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)], include_in_schema=False)


class IdeaChange(BaseModel):
    """Only the fields that are sent change."""
    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected", "pending"] | None = None
    card_type: Literal["white", "black"] | None = None
    text: str | None = None
    number_of_white_cards: Annotated[int, Field(strict=True, ge=1, le=messages_db.MAX_WHITE_CARDS)] | None = None


@router.get("/ideas", response_class=HTMLResponse)
def ideas_page():
    return admin_pages.render("admin_ideas.html")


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
