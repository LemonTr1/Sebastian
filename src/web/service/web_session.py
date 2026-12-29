"""Web 会话文件：每个会话一个 jsonl，sessions 表只做索引。"""
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from src.web.database.sql_manager import SQL_MANAGER

WEB_SESSIONS_DIR = Path.home() / ".sebastian" / "sessions" / "web"

SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_ATTACH_TAG_RE = re.compile(r"<(?:img|href)\b[^>]*>", re.IGNORECASE)
_SYSTEM_REMINDER_TAG_RE = re.compile(r"</?SYSTEM_REMINDER>", re.IGNORECASE)
TITLE_MAX_LEN = 30

INTERRUPTED_TOOL_RESULT = (
    "[会话中断] 进程在该工具执行完成前被终止，未获得结果。"
    "请勿假设该调用成功，需要时重新调用。"
)


def repair_tool_call_contract(context: list[dict]) -> list[dict]:
    """修复 OpenAI 消息契约：每个 tool_call 必须有对应 tool 响应，孤立 tool 消息丢弃。"""
    repaired: list[dict] = []
    pending: list[str] = []
    seq = 0

    def flush_pending() -> None:
        nonlocal pending
        for call_id in pending:
            repaired.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": INTERRUPTED_TOOL_RESULT,
            })
        pending = []

    for message in context:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "tool":
            call_id = message.get("tool_call_id")
            if call_id and call_id in pending:
                pending.remove(call_id)
                repaired.append(message)
            continue

        flush_pending()
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                if not call.get("id"):
                    seq += 1
                    call["id"] = f"call_restore_{seq}"
            pending = [
                call["id"]
                for call in message.get("tool_calls") or []
                if call.get("id")
            ]
        repaired.append(message)

    flush_pending()
    return repaired


def _derive_title(path: Path) -> str:
    """取第一条用户消息作为标题，去掉图片标记并截断"""
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                content = message.get("content")
                if not isinstance(content, str):
                    continue
                text = " ".join(_ATTACH_TAG_RE.sub("", content).split())
                text = " ".join(_SYSTEM_REMINDER_TAG_RE.sub("", text).split())
                if text:
                    return text[:TITLE_MAX_LEN]
    except OSError:
        pass
    return "新会话"


def sync_web_sessions() -> None:
    """扫描会话目录，把 sessions 索引表与文件对齐"""
    WEB_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    records = []
    for path in WEB_SESSIONS_DIR.glob("*.jsonl"):
        if not SESSION_ID_RE.fullmatch(path.stem):
            continue
        updated_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        records.append((path.stem, _derive_title(path), updated_at))
    SQL_MANAGER.sync_sessions(records)


def load_web_session_messages(session_id: str) -> list[dict] | None:
    """读取会话 jsonl；session_id 非法或文件不存在返回 None"""
    if not SESSION_ID_RE.fullmatch(session_id):
        return None
    path = WEB_SESSIONS_DIR / f"{session_id}.jsonl"
    if not path.is_file():
        return None
    messages = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict):
                messages.append(message)
    return messages


def create_web_session() -> str:
    """新建空会话文件并写入索引表，返回 session_id"""
    WEB_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    session_id = secrets.token_hex(16)
    (WEB_SESSIONS_DIR / f"{session_id}.jsonl").touch()
    sync_web_sessions()
    return session_id


def ensure_web_session(session_id: str) -> bool:
    """确保指定 session_id 的会话文件存在（如定时任务专用会话）；非法 id 返回 False"""
    if not SESSION_ID_RE.fullmatch(session_id):
        return False
    WEB_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = WEB_SESSIONS_DIR / f"{session_id}.jsonl"
    if not path.exists():
        path.touch()
        sync_web_sessions()
    return True


def delete_web_session(session_id: str) -> bool:
    """删除会话 json 文件与索引行；不存在返回 False"""
    if not SESSION_ID_RE.fullmatch(session_id):
        return False
    path = WEB_SESSIONS_DIR / f"{session_id}.jsonl"
    existed = path.is_file()
    if existed:
        path.unlink()
    removed = SQL_MANAGER.delete_session(session_id)
    return existed or removed


def rename_web_session(session_id: str, title: str) -> bool:
    """重命名会话索引标题；会话不存在返回 False"""
    if not SESSION_ID_RE.fullmatch(session_id):
        return False
    return SQL_MANAGER.rename_session(session_id, title)


def save_web_session_messages(session_id: str, messages: list[dict]) -> None:
    """全量写入会话 jsonl：跳过 system，图片 base64 不入盘，原子替换"""
    if not SESSION_ID_RE.fullmatch(session_id):
        return
    from src.utils.compaction_pipeline import message_without_images

    WEB_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = WEB_SESSIONS_DIR / f"{session_id}.jsonl"
    temp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with temp.open("w", encoding="utf-8") as f:
            for message in messages:
                if message.get("role") == "system":
                    continue
                f.write(json.dumps(message_without_images(message), ensure_ascii=False) + "\n")
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
