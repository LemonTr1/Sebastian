import secrets
from datetime import datetime, timezone
from pathlib import Path
from pwdlib import PasswordHash
from sqlmodel import Field, Session, SQLModel, create_engine, delete, select
from src.utils.user_info import get_username

DB_PATH = Path(__file__).parent / "sessions.db"

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _naive_utc(value: datetime) -> datetime:
    """SQLite 取回的 datetime 不带时区，统一折算成 UTC 的 naive 时间再比较。"""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


class Admin(SQLModel, table=True):
    """表模型"""
    username: str = Field(primary_key=True)
    hashed_passwd: str
    must_change_passwd: bool = Field(default=True)

class AdminSession(SQLModel, table=True):
    """登录会话：Cookie 只放随机 token，状态存在服务端，可主动吊销。"""

    __tablename__ = "admin_session"

    token: str = Field(default_factory=lambda: secrets.token_urlsafe(32), primary_key=True)
    username: str = Field(index=True)  # 不声明外键：SQLite 默认不校验，改用户名时由代码同步
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime = Field(index=True)

class Sessions(SQLModel, table=True):
    """会话表"""
    session_id: str = Field(default_factory=lambda: secrets.token_hex(16), primary_key=True)
    title: str = Field(default="新会话")
    updated_at: datetime = Field(default_factory=utcnow, index=True)  # 创建时写入，之后每次修改覆盖


class SQLManager:
    def __init__(self):
        self.password_hasher = PasswordHash.recommended()
        self.engine = create_engine(
            f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False}
        )
        self.create_all()
        self.init_default_admin()

    def create_all(self):
        """按照表模型创建所有表"""
        SQLModel.metadata.create_all(self.engine)

    def create_db_session(self):
        """创建数据库会话依赖项，通过Depends注入"""
        with Session(self.engine) as session:
            yield session

    def init_default_admin(self):
        """初始化默认管理员；已有任意管理员则跳过"""
        username = get_username()
        with Session(self.engine) as db_session:
            """with代码块包含了事务回滚"""
            if db_session.exec(select(Admin)).first() is not None:
                return
            db_session.add(
                Admin(
                    username=username,
                    hashed_passwd=self.password_hasher.hash("admin"),
                    must_change_passwd=True,
                )
            )
            db_session.commit()

    def set_cookie(self, username: str, time: datetime) -> str:
        """设置登录Cookie"""
        with Session(self.engine) as db_session:
            # 登录时顺手批量清理已过期的会话
            db_session.exec(
                delete(AdminSession).where(AdminSession.expires_at <= utcnow())
            )
            token = secrets.token_urlsafe(32)
            db_session.add(AdminSession(token=token, username=username, expires_at=utcnow()+ time))
            db_session.commit()
        return token

    def delete_cookie(self, token: str):
        """删除登录Cookie"""
        with Session(self.engine) as db_session:
            db_session.exec(delete(AdminSession).where(AdminSession.token == token))
            db_session.commit()

    def add_admin(self, admin: Admin, old_username: str | None = None):
        """保存管理员：old_username 存在时按旧主键更新（支持改名），否则按当前主键新增"""
        with Session(self.engine) as db_session:
            record = db_session.get(Admin, old_username or admin.username)
            if record is None:
                db_session.add(admin)
            else:
                record.username = admin.username
                record.hashed_passwd = admin.hashed_passwd
                record.must_change_passwd = admin.must_change_passwd
                db_session.add(record)
            db_session.commit()

    def rename_login_sessions(self, old_username: str, new_username: str):
        """改用户名时同步会话，否则旧会话查不到管理员会被登出。"""
        with Session(self.engine) as db_session:
            records = db_session.exec(
                select(AdminSession).where(AdminSession.username == old_username)
            ).all()
            for record in records:
                record.username = new_username
                db_session.add(record)
            db_session.commit()

    def get_admin_by_token(self, token: str) -> Admin | None:
        """根据 token 获取管理员"""
        with Session(self.engine) as db_session:
            record = db_session.exec(select(AdminSession).where(AdminSession.token == token)).first()
            if record is None:
                return None
            # 检查会话是否过期
            if _naive_utc(record.expires_at) <= _naive_utc(utcnow()):
                db_session.delete(record)
                db_session.commit()
                return None
            admin = db_session.exec(select(Admin).where(Admin.username == record.username)).first()
            if admin is None:
                return None
            return admin

    def get_admin_by_username(self, username: str) -> Admin | None:
        """根据用户名获取管理员"""
        with Session(self.engine) as db_session:
            return db_session.exec(select(Admin).where(Admin.username == username)).first()

    def list_sessions(self) -> list[Sessions]:
        """按最后活跃时间倒序列出会话索引"""
        with Session(self.engine) as db_session:
            return list(
                db_session.exec(select(Sessions).order_by(Sessions.updated_at.desc())).all()
            )

    def sync_sessions(self, records: list[tuple[str, str, datetime]]):
        """用目录扫描结果对齐 sessions 索引表：新增、更新、删除失效行"""
        with Session(self.engine) as db_session:
            existing = {s.session_id: s for s in db_session.exec(select(Sessions)).all()}
            seen = set()
            for session_id, title, updated_at in records:
                seen.add(session_id)
                record = existing.get(session_id)
                if record is None:
                    db_session.add(
                        Sessions(session_id=session_id, title=title, updated_at=updated_at)
                    )
                else:
                    # 默认标题由首条用户消息补全；手动重命名过的标题保持不变
                    if record.title in ("", "新会话"):
                        record.title = title
                    record.updated_at = updated_at
                    db_session.add(record)
            for session_id, record in existing.items():
                if session_id not in seen:
                    db_session.delete(record)
            db_session.commit()

    def rename_session(self, session_id: str, title: str) -> bool:
        """修改会话索引标题；会话不存在返回 False"""
        with Session(self.engine) as db_session:
            record = db_session.get(Sessions, session_id)
            if record is None:
                return False
            record.title = title
            db_session.add(record)
            db_session.commit()
            return True

    def delete_session(self, session_id: str) -> bool:
        """删除会话索引行；不存在返回 False"""
        with Session(self.engine) as db_session:
            record = db_session.get(Sessions, session_id)
            if record is None:
                return False
            db_session.delete(record)
            db_session.commit()
            return True

SQL_MANAGER = SQLManager()
