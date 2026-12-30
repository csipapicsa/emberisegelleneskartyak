"""/admin/: the start page with a button for every admin page, and logging in and out."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict

from server import admin_auth, admin_pages
from server.admin_auth import require_admin, require_same_origin

router = APIRouter(prefix="/admin", include_in_schema=False)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str


@router.get("")
def without_slash():
    return RedirectResponse("/admin/")


@router.get("/", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def home_page():
    return admin_pages.render("admin_home.html")


@router.get("/login", response_class=HTMLResponse)
def login_page():
    return admin_pages.render("admin_login.html")


@router.post("/login", status_code=204, dependencies=[Depends(require_same_origin)])
async def log_in(login: Login, request: Request, response: Response):
    await admin_auth.log_in(request, response, login.password)


@router.post("/logout", status_code=204, dependencies=[Depends(require_same_origin)])
async def log_out(response: Response):
    admin_auth.log_out(response)
