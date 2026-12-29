"""FastAPI 应用入口：Jinja2 页面与认证路由。"""
import re
import secrets
from pathlib import Path
from typing import Annotated
from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from src.logs.app_log import get_log
from src.utils.agent_mode import AGENT_MODE
from src.web.database.sql_manager import Admin, SQL_MANAGER
from src.web.service.account import change_credentials
from src.web.service.commands import WEB_COMMANDS, execute_command
from src.web.service.run_manager import RUN_MANAGER
from src.web.service.session import (
    SESSION_COOKIE,
    SESSION_TTL,
    create_login_session,
    get_admin_by_token,
    require_admin,
    revoke_login_session,
)
from src.web.service.login import LoginService
from src.web.service.web_session import (
    create_web_session,
    delete_web_session,
    load_web_session_messages,
    rename_web_session,
)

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
        context={
            "admin": admin,
            "sessions": SQL_MANAGER.list_sessions(),
            "slash_commands": WEB_COMMANDS,
            "agent_mode": AGENT_MODE.get(),
        },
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


MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class RunRequest(BaseModel):
    prompt: str


class ResolveRequest(BaseModel):
    decision: str
    answer: str | None = None


class CommandRequest(BaseModel):
    command: str
    session_id: str | None = None


class RenameSessionRequest(BaseModel):
    title: str


@app.post("/api/sessions", status_code=201)
def create_session(admin: Admin = Depends(require_admin)) -> dict:
    session_id = create_web_session()
    return {"session_id": session_id, "title": "新会话"}


@app.patch("/api/sessions/{session_id}")
def rename_session(
    session_id: str,
    payload: RenameSessionRequest,
    admin: Admin = Depends(require_admin),
) -> dict:
    title = " ".join(payload.title.split())[:80]
    if not title:
        raise HTTPException(status_code=400, detail="标题不能为空")
    if not rename_web_session(session_id, title):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"session_id": session_id, "title": title}


@app.delete("/api/sessions/{session_id}")
def delete_session(
    session_id: str,
    admin: Admin = Depends(require_admin),
) -> dict:
    if RUN_MANAGER.is_session_active(session_id):
        raise HTTPException(status_code=409, detail="任务执行中，无法删除会话")
    if not delete_web_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@app.get("/api/sessions/{session_id}/active-run")
def active_run(
    session_id: str,
    admin: Admin = Depends(require_admin),
) -> dict:
    run = RUN_MANAGER.get_active_run(session_id)
    if run is None:
        return {"run": None, "interactions": []}
    return {
        "run": run,
        "interactions": RUN_MANAGER.get_interactions(run["run_id"]) or [],
    }


@app.get("/api/sessions/{session_id}/messages")
def session_messages(
    session_id: str,
    admin: Admin = Depends(require_admin),
) -> dict:
    messages = load_web_session_messages(session_id)
    if messages is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"session_id": session_id, "messages": messages}


@app.post("/api/uploads")
async def upload_file(
    file: Annotated[UploadFile, File()],
    admin: Admin = Depends(require_admin),
) -> dict:
    original_name = Path(file.filename or "").name.strip()
    if not original_name or original_name in (".", ".."):
        raise HTTPException(status_code=400, detail="仅支持上传文件，不支持目录")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="文件不能超过 10 MB")
    safe_name = re.sub(r"[^\w.\-]", "_", original_name)[:60] or "file"
    saved_path = Path("/tmp") / f"sebastian_web_{secrets.token_hex(8)}_{safe_name}"
    saved_path.write_bytes(content)
    return {"path": str(saved_path)}


@app.post("/api/sessions/{session_id}/runs", status_code=202)
def create_run(
    session_id: str,
    payload: RunRequest,
    admin: Admin = Depends(require_admin),
) -> dict:
    if load_web_session_messages(session_id) is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    run = RUN_MANAGER.start_run(session_id, payload.prompt)
    if run is None:
        raise HTTPException(status_code=409, detail="已有任务执行中")
    return {"run_id": run.run_id, "status": "running"}


@app.get("/api/runs/{run_id}")
def get_run(
    run_id: int,
    admin: Admin = Depends(require_admin),
) -> dict:
    run = RUN_MANAGER.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行不存在")
    return run


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(
    run_id: int,
    admin: Admin = Depends(require_admin),
) -> dict:
    result, error = RUN_MANAGER.cancel_run(run_id)
    if error == "not_found":
        raise HTTPException(status_code=404, detail="运行不存在")
    return result


@app.get("/api/runs/{run_id}/interactions")
def run_interactions(
    run_id: int,
    admin: Admin = Depends(require_admin),
) -> list[dict]:
    interactions = RUN_MANAGER.get_interactions(run_id)
    if interactions is None:
        raise HTTPException(status_code=404, detail="运行不存在")
    return interactions


@app.post("/api/commands")
def run_command(
    payload: CommandRequest,
    admin: Admin = Depends(require_admin),
) -> dict:
    result, error = execute_command(payload.command, payload.session_id)
    if error is not None:
        status_code, detail = error
        raise HTTPException(status_code=status_code, detail=detail)
    return result


@app.post("/api/interactions/{interaction_id}/resolve")
def resolve_interaction(
    interaction_id: int,
    payload: ResolveRequest,
    admin: Admin = Depends(require_admin),
) -> dict:
    record, error = RUN_MANAGER.resolve_interaction(
        interaction_id, payload.decision, payload.answer
    )
    if error == "not_found":
        raise HTTPException(status_code=404, detail="记录不存在")
    if error == "mismatch":
        raise HTTPException(status_code=400, detail="decision 与 kind 不匹配")
    if error == "empty_answer":
        raise HTTPException(status_code=400, detail="回答不能为空")
    return record
