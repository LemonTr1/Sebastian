"""管理员账户服务：密码与用户名修改。"""
from src.logs.app_log import get_log
from src.web.database.sql_manager import Admin, SQL_MANAGER
from src.web.service.session import rename_login_sessions

logger = get_log()

def change_credentials(
    admin: Admin,
    current_password: str,
    new_username: str,
    new_password: str,
    confirm_password: str,
) -> str | None:
    """校验并保存管理员改密信息；成功返回 None，失败返回错误提示。"""
    try:
        password_ok = SQL_MANAGER.password_hasher.verify(
            current_password, admin.hashed_passwd
        )
    except Exception as exc:
        logger.error(f"密码校验异常：{exc}")
        password_ok = False

    if not password_ok:
        return "当前密码不正确"
    if not new_username:
        return "用户名不能为空"
    if new_password != confirm_password:
        return "两次输入的新密码不一致"
    if len(new_password) < 5:
        return "新密码至少 5 位"
    if (
        new_username != admin.username
        and SQL_MANAGER.get_admin_by_username(new_username) is not None
    ):
        return "用户名已被占用"

    old_username = admin.username
    admin.username = new_username
    admin.hashed_passwd = SQL_MANAGER.password_hasher.hash(new_password)
    admin.must_change_passwd = False
    SQL_MANAGER.add_admin(admin, old_username)
    if old_username != new_username:
        rename_login_sessions(old_username, new_username)
    return None
