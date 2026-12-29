"""登录会话与认证依赖：状态存服务端，Cookie 只放随机 token。"""
from datetime import timedelta
from fastapi import Cookie, Depends, HTTPException
from src.web.database.sql_manager import Admin, SQL_MANAGER

SESSION_COOKIE = "session"
SESSION_TTL = timedelta(days=7)

def create_login_session(username: str) -> str:
    """登录成功后写入一条服务端会话，返回要放进 Cookie 的 token。"""
    token = SQL_MANAGER.set_cookie(username, SESSION_TTL)
    return token

def revoke_login_session(token: str) -> None:
    """退出登录：删掉服务端记录，Cookie 里残留的 token 立即失效。"""
    if not token:
        return
    SQL_MANAGER.delete_cookie(token)

def rename_login_sessions(old_username: str, new_username: str) -> None:
    """改用户名时同步会话，否则旧会话查不到管理员会被登出。"""
    SQL_MANAGER.rename_login_sessions(old_username, new_username)

def get_admin_by_token(
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE)
) -> Admin | None:
    """页面用：未登录、token 无效或过期都返回 None，交给路由决定跳转。"""
    if not token:
        return None

    return SQL_MANAGER.get_admin_by_token(token)


def require_admin(admin: Admin | None = Depends(get_admin_by_token)) -> Admin:
    """JSON 接口用：未登录 401，未完成首次改密 403。"""
    if admin is None:
        raise HTTPException(status_code=401, detail="未登录")
    if admin.must_change_passwd:
        raise HTTPException(status_code=403, detail="请先修改密码")
    return admin
