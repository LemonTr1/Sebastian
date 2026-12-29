"""FastAPI 应用入口：Jinja2 页面与认证路由。"""
from pathlib import Path
from typing import Annotated
from fastapi import Cookie, Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from src.logs.app_log import get_log
from src.web.database.sql_manager import Admin
from src.web.service.account import change_credentials
from src.web.service.session import (
    SESSION_COOKIE,
    SESSION_TTL,
    create_login_session,
    get_admin_by_token,
    revoke_login_session,
)
from src.web.service.login import LoginService

logger = get_log()

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="Sebastian Web")

@app.get("/login")
def login_page(request: Request, admin: Admin | None = Depends(get_admin_by_token)) -> Response:
    if admin is not None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": None},
    )


@app.post("/login")
def login_submit(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    """以x-www-form-urlencoded 格式提交用户名和密码登录"""
    admin = LoginService.authenticate(username, password)
    if admin is None:
        logger.error(f"用户 {username} 登录失败")
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": "用户名或密码错误"},
            status_code=400,
        )

    token = create_login_session(admin.username)
    logger.info(f"用户 {admin.username} 登录成功")

    target = "/change-password" if admin.must_change_passwd else "/"
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=False,  # 本地跑 HTTP；上 HTTPS 后改成 True
        path="/",
    )
    return response


@app.post("/logout")
def logout(
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None
) -> Response:
    revoke_login_session(token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@app.get("/")
def index(request: Request, admin: Admin | None = Depends(get_admin_by_token)) -> Response:
    if admin is None:
        return RedirectResponse("/login", status_code=303)
    if admin.must_change_passwd:
        return RedirectResponse("/change-password", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"admin": admin},
    )

@app.get("/change-password")
def change_password_page(
    request: Request,
    admin: Admin | None = Depends(get_admin_by_token),
) -> Response:
    if admin is None:
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="change_password.html",
        context={"admin": admin, "error": None},
    )


@app.post("/change-password")
def change_password_submit(
    request: Request,
    current_password: Annotated[str, Form()],
    new_username: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
    admin: Annotated[Admin | None, Depends(get_admin_by_token)],
) -> Response:
    """以x-www-form-urlencoded 格式提交用户名、密码和确认密码修改密码"""
    if admin is None:
        return RedirectResponse("/login", status_code=303)

    error = change_credentials(
        admin,
        current_password,
        new_username,
        new_password,
        confirm_password,
    )
    if error:
        return templates.TemplateResponse(
            request=request,
            name="change_password.html",
            context={"admin": admin, "error": error},
            status_code=400,
        )

    return RedirectResponse("/", status_code=303)
