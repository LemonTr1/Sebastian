"""REPL 输入：readline 斜杠命令补全（Tab）。

没有 prompt_toolkit，也没有提示符重绘：补全由 readline 处理，
输入行就是普通 input()。
"""
from __future__ import annotations

try:
    import readline
except ImportError:  # pragma: no cover - 非 POSIX 环境
    readline = None

from src.utils.slash_commands import match_commands


def _completer(text: str, state: int):
    """readline 补全回调：按前缀返回斜杠命令。"""
    matches = match_commands(text)
    if state < len(matches):
        return matches[state]
    return None


def _setup_readline() -> None:
    if readline is None:
        return
    readline.set_completer(_completer)
    # 分隔符置空：按整行匹配，回车补全后直接变成完整命令
    readline.set_completer_delims("")
    readline.parse_and_bind("tab: complete")


_setup_readline()


def completing_input(prompt="") -> str:
    """读取一行输入；prompt 可为字符串或返回字符串的 callable。"""
    if callable(prompt):
        prompt = prompt()
    return input(prompt)
