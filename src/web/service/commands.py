"""Web 斜杠命令：复用 CLI 的同一套命令语义，返回纯文本结果。"""
import json

from src.logs.app_log import get_log
from src.utils.agent_mode import AGENT_MODE
from src.utils.slash_commands import SLASH_COMMANDS
from src.utils.thinking import LEVELS, detect_provider, thinking_options
from src.utils.thinking_state import THINKING_STATE
from src.web.service.run_manager import RUN_MANAGER
from src.web.service.web_session import (
    load_web_session_messages,
    repair_tool_call_contract,
    save_web_session_messages,
    sync_web_sessions,
)

logger = get_log()

# Web 模式不提供 /quit、/exit（退出登录用页面按钮或退出接口）
WEB_COMMANDS = {
    command: description
    for command, description in SLASH_COMMANDS.items()
    if command not in ("/quit", "/exit")
}


def _shorten(text: object, limit: int = 120) -> str:
    value = str(text).replace("\n", " ").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def _tool_summary(description: str, limit: int = 100) -> str:
    for raw_line in description.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ">")):
            continue
        line = line.replace("**", "").replace("`", "").lstrip("- ").strip()
        if line:
            return _shorten(line, limit)
    return ""


def _ok(output: str, **extra):
    payload = {"ok": True, "output": output}
    payload.update(extra)
    return payload, None


def _fail(status: int, detail: str):
    return None, (status, detail)


def _cmd_help() -> str:
    width = max(len(command) for command in WEB_COMMANDS)
    lines = ["可用命令："]
    for command, description in WEB_COMMANDS.items():
        lines.append(f"  {command:<{width}}  {description}")
    lines.append("")
    lines.append("思考强度：/model 查看档位，/model <编号> 切换")
    return "\n".join(lines)


def _cmd_tools() -> str:
    from src.tools.tools_registry import get_tools_registry

    registry = get_tools_registry()
    tools, _ = registry.get_tools_for_agent("Brain_Agent")
    if not tools:
        return "主 Agent 当前没有可用工具"
    rows = []
    for _, schema in tools:
        function = schema.get("function", {})
        rows.append((function.get("name", "unknown"), function.get("description") or ""))
    lines = [f"主 Agent 可用工具（{len(rows)}）："]
    for name, description in sorted(rows):
        hitl = " [HITL]" if registry.is_hitl_tool(name) else ""
        summary = _tool_summary(description) or "(无描述)"
        lines.append(f"- {name}{hitl}: {summary}")
    return "\n".join(lines)


def _cmd_cron() -> str:
    from src.utils.cron_job_manager import get_cron_job_manager

    manager = get_cron_job_manager()
    with manager.cron_lock:
        jobs = sorted(manager.scheduled_jobs.values(), key=lambda job: job.id)
    if not jobs:
        return "当前没有定时任务"
    lines = [f"定时任务（{len(jobs)}）："]
    for job in jobs:
        mode = "持久化" if job.durable else "一次性"
        lines.append(f"- {job.id}  [{job.cron}]  {mode}  {_shorten(job.prompt)}")
    return "\n".join(lines)


def _cmd_background() -> str:
    from src.utils.background_task_manager import get_background_task_manager

    tasks = get_background_task_manager().list_running_tasks()
    if not tasks:
        return "当前没有正在运行的后台任务"
    lines = [f"后台任务（{len(tasks)}）："]
    for task in tasks:
        args = _shorten(json.dumps(task["tool_args"], ensure_ascii=False), 100)
        lines.append(f"- {task['bg_id']}  {task['tool_name']}  {args}")
    return "\n".join(lines)


def _cmd_model(arg: str):
    from src.config import BASE_URL, MODEL

    provider = detect_provider(BASE_URL)
    if provider is None:
        return _fail(400, "当前 BASE_URL 未识别厂商，无法设置思考强度")
    options = thinking_options(provider, MODEL)
    current = THINKING_STATE.snapshot()

    if not arg:
        lines = [f"当前模型：{MODEL}", "思考强度："]
        choices = []
        for index, option in enumerate(options, 1):
            marker = "*" if option["level"] == current else " "
            note = "" if option["available"] else f"（{option['note']}）"
            lines.append(f"{marker} {index}. {option['label']}{note}")
            choices.append({
                "index": index,
                "level": option["level"],
                "label": option["label"],
                "available": option["available"],
                "current": option["level"] == current,
            })
        lines.append("使用 /model <编号> 切换思考强度，或直接点击下方选项")
        return _ok("\n".join(lines), options=choices)

    option = None
    if arg.isdigit():
        index = int(arg)
        if 1 <= index <= len(options):
            option = options[index - 1]
    elif arg.lower() in LEVELS:
        option = next(o for o in options if o["level"] == arg.lower())
    if option is None:
        return _fail(400, "无效编号或档位，使用 /model 查看可选档位")
    if not option["available"]:
        return _fail(400, f"无法选择：{option['note']}")
    if RUN_MANAGER.is_active():
        return _fail(409, "任务执行中，无法切换思考强度")
    THINKING_STATE.set(option["level"])
    return _ok(f"思考强度已设置为：{option['label']}")


def _cmd_compact(session_id: str | None):
    if not session_id:
        return _fail(400, "请先选择或新建会话")
    if RUN_MANAGER.is_active():
        return _fail(409, "任务执行中，无法压缩历史")
    messages = load_web_session_messages(session_id)
    if messages is None:
        return _fail(404, "会话不存在")
    if not messages:
        return _ok("当前会话没有可压缩的历史")
    messages = repair_tool_call_contract(messages)

    from src.utils.compaction_pipeline import compact_history

    try:
        compacted = compact_history(messages)
    except Exception as exc:
        logger.error(f"手动压缩失败：{exc}")
        return _fail(500, f"压缩失败：{exc}")
    save_web_session_messages(session_id, compacted)
    sync_web_sessions()
    return _ok("已压缩历史对话")


def _switch_mode(mode: str, text: str):
    if RUN_MANAGER.is_active():
        return _fail(409, "任务执行中，无法切换模式")
    AGENT_MODE.set(mode)
    return _ok(text, mode=mode)


def execute_command(text: str, session_id: str | None = None):
    """执行斜杠命令，返回 (payload, error)；error 为 (状态码, 详情)。"""
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return _fail(400, "不是斜杠命令")
    parts = raw.split(maxsplit=1)
    command = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if command not in WEB_COMMANDS:
        return _fail(400, f"未知命令：{command}")

    if command == "/help":
        return _ok(_cmd_help())
    if command == "/tools":
        return _ok(_cmd_tools())
    if command == "/cron":
        return _ok(_cmd_cron())
    if command == "/background":
        return _ok(_cmd_background())
    if command == "/model":
        return _cmd_model(arg)
    if command == "/compact":
        return _cmd_compact(session_id)
    if command == "/plan":
        return _switch_mode(
            AGENT_MODE.PLAN,
            "已进入 Plan 模式（只读规划），输入 /approvals 退出并执行",
        )
    if command == "/approvals":
        return _switch_mode(
            AGENT_MODE.BUILD,
            "已进入审批执行模式（Build，全部工具可用，危险操作需人工审批），输入 /plan 进入规划，/yolo 免审批",
        )
    if command == "/yolo":
        return _switch_mode(
            AGENT_MODE.AUTO,
            "已进入 YOLO 免审批模式（全部工具可用，所有工具调用不再人工审批，请谨慎使用），输入 /approvals 恢复审批",
        )
    return _fail(400, f"未实现的命令：{command}")
