"""REPL 输入：prompt_toolkit 仅用于斜杠命令补全，其余行为就是普通 input()。
"""
from __future__ import annotations

import os
import sys

from src.utils.slash_commands import match_commands, resolve_enter

try:
    from prompt_toolkit import prompt as pt_prompt
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.shortcuts import CompleteStyle
    _PT_AVAILABLE = True
except ImportError:  # pragma: no cover - 精简安装时回退
    pt_prompt = None
    KeyBindings = None
    CompleteStyle = None
    _PT_AVAILABLE = False

    class Completer:
        pass

    Completion = None


class SlashCommandCompleter(Completer):
    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        for cmd in match_commands(text):
            yield Completion(cmd, start_position=-len(text))


def build_key_bindings():
    """Enter：唯一候选时补全并提交；多个候选时留在菜单里继续选。"""
    kb = KeyBindings()

    @kb.add("c-m", eager=True)
    def _(event):
        buf = event.current_buffer
        action, value = resolve_enter(buf.text)
        if action == "submit":
            if value is not None and value != buf.text:
                buf.text = value
                buf.cursor_position = len(value)
            buf.validate_and_handle()
            return
        event.app.output.bell()

    return kb


def _is_tty() -> bool:
    if os.environ.get("TERM", "").lower() in ("", "dumb", "unknown"):
        return False
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def completing_input(prompt="") -> str:
    """读取一行输入；prompt 可为字符串或返回字符串的 callable。"""
    if callable(prompt):
        prompt = prompt()

    if not _PT_AVAILABLE or not _is_tty():
        return input(prompt)

    try:
        return pt_prompt(
            prompt,
            completer=SlashCommandCompleter(),
            complete_while_typing=True,
            complete_style=CompleteStyle.MULTI_COLUMN,
            reserve_space_for_menu=6,
            key_bindings=build_key_bindings(),
        )
    except (EOFError, KeyboardInterrupt):
        raise
    except Exception:
        # prompt_toolkit 初始化/渲染失败时退回普通 input
        return input(prompt)
