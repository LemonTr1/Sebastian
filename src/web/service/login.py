"""登录校验：用户名 + pwdlib 密码验证。"""
from sqlmodel import Session, select
from src.logs.app_log import get_log
from src.web.database.sql_manager import Admin, SQL_MANAGER

logger = get_log()

class LoginService:
    """只负责“用户名 + 密码 → Admin 或 None”，不碰 Cookie。"""
    @staticmethod
    def authenticate(username: str, password: str) -> Admin | None:
        """根据用户名和密码校验登录，password为明文"""
        admin = SQL_MANAGER.get_admin_by_username(username)
        if admin is None:
            return None

        try:
            ok = SQL_MANAGER.password_hasher.verify(password, admin.hashed_passwd)
        except Exception as exc:
            # 哈希格式损坏等异常，一律视为登录失败
            logger.error(f"密码校验异常：{exc}")
            return None

        return admin if ok else None
