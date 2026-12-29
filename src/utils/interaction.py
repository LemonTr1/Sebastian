"""终端交互：审批与提问，默认 300 秒未响应视为拒绝。

没有提示符重绘，也没有可插拔 handler：Agent 线程需要审批时就在终端读一行。
"""
import json
import os
import queue
import re
import select
import shutil
import sys
import threading

import typer

# 与 cli.read_user_message 共用的终端 I/O 锁，避免两个线程同时读 stdin
TERMINAL_IO_LOCK = threading.Lock()

MAX_DISPLAY_CHARS = 2000
DEFAULT_TIMEOUT = 300

# Web 模式：在运行线程内绑定交互处理器，terminal_* 自动委托给处理器
_INTERACTION_HANDLER = threading.local()


def set_interaction_handler(handler) -> None:
    """绑定当前线程的交互处理器（Web 模式使用）"""
    _INTERACTION_HANDLER.handler = handler


def clear_interaction_handler() -> None:
    """解除当前线程的交互处理器"""
    _INTERACTION_HANDLER.handler = None


def _current_interaction_handler():
    return getattr(_INTERACTION_HANDLER, "handler", None)


def terminal_ok() -> bool:
    """是否具备可交互终端（审批/提问可安全读取 stdin）。"""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def sanitize(text) -> str:
    """去除 ANSI 转义与不可打印控制字符，防止 LLM 输出造成终端注入。"""
    s = str(text)
    s = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", s)
    s = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", s)
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s)
    return s


def _truncate(text: str, limit: int = MAX_DISPLAY_CHARS) -> str:
    # 终端块最多占约 12 行；避免 2000 字在 80 列下把整屏占满
    cols = max(20, shutil.get_terminal_size((80, 20)).columns)
    limit = min(limit, cols * 12)
    if len(text) <= limit:
        return text
    return text[:limit] + f"...(已截断，共 {len(text)} 字符)"


def _use_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    return terminal_ok()


def _yellow(text: str = "") -> str:
    if not text or not _use_color():
        return text
    return typer.style(text, fg=typer.colors.YELLOW, bold=True)


def _format_args(tool_args: dict) -> str:
    if not tool_args:
        return "  (无参数)"
    lines = []
    for key, value in tool_args.items():
        if isinstance(value, (dict, list)):
            value_str = json.dumps(value, ensure_ascii=False, indent=2)
        else:
            value_str = str(value)
        lines.append(f"  {sanitize(key)}: {sanitize(value_str)}")
    return "\n".join(lines)


def _discard_pending_input(fd: int | None) -> None:
    """超时后丢弃用户已键入但未提交的字符，避免污染下一次输入。"""
    if fd is None or os.name != "posix":
        return
    try:
        import termios
        termios.tcflush(fd, termios.TCIFLUSH)
    except Exception:
        pass


def _read_line(prompt: str, timeout: float | None = DEFAULT_TIMEOUT) -> str | None:
    """读取一行；超时返回 None，EOF 抛 EOFError。

    POSIX 终端用 select 实现真正的超时；没有 fileno 的环境（测试/特殊流）
    退回守护线程 + 队列，避免主线程永久阻塞。
    """
    if timeout is None:
        return input(prompt)

    sys.stdout.write(prompt)
    sys.stdout.flush()

    fd = None
    if os.name == "posix":
        try:
            fd = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            fd = None

    if fd is not None:
        try:
            ready, _, _ = select.select([fd], [], [], timeout)
        except (OSError, ValueError):
            ready = None
        if ready is not None:
            if not ready:
                _discard_pending_input(fd)
                return None
            line = sys.stdin.readline()
            if line == "":
                raise EOFError
            return line.rstrip("\r\n")

    result: queue.Queue = queue.Queue(maxsize=1)

    def reader():
        try:
            result.put(("line", sys.stdin.readline()))
        except BaseException as e:  # EOF/KeyboardInterrupt 原样抛回主线程
            result.put(("error", e))

    threading.Thread(target=reader, daemon=True).start()
    try:
        kind, value = result.get(timeout=timeout)
    except queue.Empty:
        return None
    if kind == "error":
        raise value
    if value == "":
        raise EOFError
    return value.rstrip("\r\n")


def terminal_confirm(
    tool_name: str,
    tool_args: dict | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    agent_name: str | None = None,
) -> bool:
    """终端版审批（Web 模式下委托给线程绑定的处理器）。空输入/EOF/非交互终端/超时均默认拒绝。"""
    handler = _current_interaction_handler()
    if handler is not None:
        return handler.approve(tool_name, tool_args or {}, timeout=timeout, agent_name=agent_name)

    if not terminal_ok():
        return False

    tool_args = tool_args or {}
    lines = ["", _yellow("=" * 56)]
    if agent_name:
        lines.append(_yellow(f"[审批] {sanitize(agent_name)} 请求执行工具：{sanitize(tool_name)}"))
    else:
        lines.append(_yellow(f"[审批] Agent 请求执行工具：{sanitize(tool_name)}"))
    lines.extend([
        _yellow("-" * 56),
        _yellow(_truncate(_format_args(tool_args))),
        _yellow("-" * 56),
    ])
    typer.echo("\n".join(lines))

    with TERMINAL_IO_LOCK:
        try:
            answer = _read_line(_yellow("是否允许？[y/N] "), timeout)
        except (EOFError, KeyboardInterrupt):
            typer.echo(_yellow("[审批] 未获得输入，已拒绝"))
            return False

    if answer is None:
        typer.echo(_yellow(f"[审批] {timeout:g} 秒未响应，已默认拒绝"))
        return False

    approved = answer.strip().lower() in ("y", "yes")
    typer.echo(_yellow("[审批] 已允许" if approved else "[审批] 已拒绝"))
    return approved


def _question_result(status: str, error: str | None = None) -> dict:
    return {
        "status": status,
        "answer": None,
        "selected_option": None,
        "is_free_text": False,
        "error": error,
    }


def terminal_question(question: str, options: list | None = None, timeout: float | None = DEFAULT_TIMEOUT) -> dict:
    """终端版提问（Web 模式下委托给线程绑定的处理器）：可输入选项编号或自由文本，超时默认拒绝。"""
    options = list(options or [])
    handler = _current_interaction_handler()
    if handler is not None:
        return handler.question(question, options, timeout)

    if not terminal_ok():
        return _question_result("unavailable", "当前环境不是交互终端")

    lines = [
        "",
        _yellow("=" * 56),
        _yellow("[提问] Agent 需要你的回答："),
        _yellow("-" * 56),
        _yellow(_truncate(sanitize(question))),
    ]
    if options:
        lines.append("")
        for index, option in enumerate(options, 1):
            lines.append(_yellow(f"  {index}) {_truncate(sanitize(option), 300)}"))
    typer.echo("\n".join(lines))

    with TERMINAL_IO_LOCK:
        while True:
            try:
                line = _read_line(_yellow("回答（编号或文本）: "), timeout)
            except (EOFError, KeyboardInterrupt):
                typer.echo(_yellow("[提问] 已取消"))
                return _question_result("cancelled", "用户中断了回答")

            if line is None:
                typer.echo(_yellow(f"[提问] {timeout:g} 秒未作答，已默认拒绝"))
                return _question_result("timeout", f"用户 {timeout:g} 秒内未作答")

            text = line.strip()
            if options and text.isdigit():
                idx = int(text)
                if 1 <= idx <= len(options):
                    chosen = options[idx - 1]
                    typer.echo(_yellow(f"[提问] 已选择：{sanitize(chosen)}"))
                    return {
                        "status": "answered",
                        "answer": chosen,
                        "selected_option": chosen,
                        "is_free_text": False,
                        "error": None,
                    }
                # 超出编号范围时按自由文本接受（例如用户想回答数字 8080）

            if text:
                typer.echo(_yellow("[提问] 已收到回答"))
                return {
                    "status": "answered",
                    "answer": text,
                    "selected_option": None,
                    "is_free_text": True,
                    "error": None,
                }

            typer.echo(_yellow("回答不能为空，请重新输入"))
