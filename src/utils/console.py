"""终端输出：普通输出 + 流式 Markdown/思考链渲染。

不做任何提示符重绘：后台任务、cron、流式回复都直接写入终端。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import threading

import typer

_write_lock = threading.RLock()
_token_streams: dict[str, "MarkdownStream"] = {}
_reasoning_streams: dict[str, "ReasoningStream"] = {}

# 思考链统一底色：ANSI bright black
_GRAY = "\x1b[90m"

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _safe(text: str) -> str:
    """去掉 ANSI 与控制字符，避免 LLM/工具输出注入终端。"""
    s = _ANSI_CSI_RE.sub("", str(text))
    s = _ANSI_OSC_RE.sub("", s)
    return _CTRL_RE.sub("", s)


def _color_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _style(code: str, text: str, base: str = "") -> str:
    """给一段文本加样式；base 是整行底色（如思考链的暗灰）。"""
    if not _color_enabled():
        return text
    return f"{code}{base}{text}\x1b[0m"


def _apply_base(text: str, base: str) -> str:
    """整行套底色：每段样式 reset 之后重新补上 base，保证普通文字也是底色。"""
    if not base or not _color_enabled():
        return text
    return base + text.replace("\x1b[0m", "\x1b[0m" + base) + "\x1b[0m"


def _inline(text: str, base: str = "") -> str:
    """行内 Markdown：粗体/斜体/行内代码/链接。"""
    text = _safe(text)
    codes = []

    def _code(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`\n]+)`", _code, text)
    text = re.sub(r"\*\*(.+?)\*\*", lambda m: _style("\x1b[1m", m.group(1), base), text)
    text = re.sub(r"__(.+?)__", lambda m: _style("\x1b[1m", m.group(1), base), text)
    text = re.sub(r"~~(.+?)~~", lambda m: _style("\x1b[2m", m.group(1), base), text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", lambda m: _style("\x1b[3m", m.group(1), base), text)
    text = re.sub(r"(?<!_)_(?!_)(.+?)(?<!_)_(?!_)", lambda m: _style("\x1b[3m", m.group(1), base), text)
    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        lambda m: f"{m.group(1)} ({_style(chr(27) + '[2m', m.group(2), base)})",
        text,
    )
    for i, code in enumerate(codes):
        # 思考链有底色时，行内代码用加粗而不是青色，保持整体暗灰
        code_style = "\x1b[1m" if base else "\x1b[36m"
        text = text.replace(f"\x00{i}\x00", _style(code_style, code, base))
    return text


def _format_line(line: str, base: str = "") -> str:
    """单行 Markdown -> ANSI 文本。代码块由 MarkdownStream 单独处理。"""
    line = _safe(line).rstrip("\r\n")
    stripped = line.strip()
    if not stripped:
        return ""

    m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
    if m:
        if base:
            out = _style("\x1b[1m", _inline(m.group(2), base), base)
        else:
            out = _style("\x1b[1m\x1b[36m", _inline(m.group(2)))
        return _apply_base(out, base)

    if re.fullmatch(r"[-*_]{3,}", stripped):
        width = max(10, min(60, shutil.get_terminal_size((80, 20)).columns - 1))
        return _apply_base(_style("\x1b[2m", "─" * width, base), base)

    m = re.match(r"^(\s*)>\s?(.*)$", line)
    if m:
        out = m.group(1) + _style("\x1b[2m", "│ ", base) + _inline(m.group(2), base)
        return _apply_base(out, base)

    m = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
    if m:
        return _apply_base(m.group(1) + "• " + _inline(m.group(2), base), base)

    m = re.match(r"^(\s*\d+\.)\s+(.*)$", line)
    if m:
        return _apply_base(m.group(1) + " " + _inline(m.group(2), base), base)

    if stripped.startswith("|") and stripped.endswith("|"):
        return _apply_base(_style("\x1b[2m", line, base), base)

    return _apply_base(_inline(line, base), base)


class MarkdownStream:
    """按行缓冲的流式 Markdown 渲染器。"""

    def __init__(self, agent: str, base_color: str = ""):
        self.agent = agent
        self.base_color = base_color
        self.buffer = ""
        self.in_code = False

    def feed(self, token: str) -> None:
        self.buffer += str(token)
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            self.emit_line(line)

    def flush(self) -> None:
        if self.buffer:
            self.emit_line(self.buffer)
            self.buffer = ""

    def emit_line(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("```"):
            if self.in_code:
                self.in_code = False
                emit(_style("\x1b[2m", "└─", self.base_color), agent=self.agent, nl=True, allow_ansi=True)
            else:
                self.in_code = True
                lang = stripped[3:].strip()
                title = f"┌─ code{f' ({lang})' if lang else ''}"
                emit(_style("\x1b[2m", title, self.base_color), agent=self.agent, nl=True, allow_ansi=True)
            return
        if self.in_code:
            emit(_style("", _safe(line), self.base_color), agent=self.agent, nl=True, allow_ansi=True)
        else:
            emit(_format_line(line, self.base_color), agent=self.agent, nl=True, allow_ansi=True)


class ReasoningStream(MarkdownStream):
    """思考链：与回复相同的 Markdown 渲染，整行保持暗灰。"""

    def __init__(self, agent: str):
        super().__init__(agent, base_color=_GRAY)


def emit(text: object = "", agent: str | None = None, nl: bool = True, allow_ansi: bool = False) -> None:
    """线程安全输出。

    allow_ansi=False 时先剥离 ANSI/控制字符，避免模型/工具输出注入终端；
    调用方自己生成的样式传 allow_ansi=True。
    """
    text = "" if text is None else str(text)
    if not allow_ansi:
        text = _safe(text)
    with _write_lock:
        typer.echo(text, nl=nl)


def emit_token(agent: str, token: str) -> None:
    """流式输出按完整行提交，并做行级 Markdown 渲染。"""
    if not token:
        return
    with _write_lock:
        stream = _token_streams.get(agent)
        if stream is None:
            stream = MarkdownStream(agent)
            _token_streams[agent] = stream
    stream.feed(token)


def emit_reasoning_token(agent: str, token: str) -> None:
    """流式输出思考链：Markdown 渲染 + 暗灰底色。"""
    if not token:
        return
    with _write_lock:
        stream = _reasoning_streams.get(agent)
        if stream is None:
            stream = ReasoningStream(agent)
            _reasoning_streams[agent] = stream
    stream.feed(token)


def flush_reasoning() -> None:
    """把未完成的思考行补一个换行输出。"""
    with _write_lock:
        streams = list(_reasoning_streams.values())
        _reasoning_streams.clear()
    for stream in streams:
        stream.flush()


def flush_tokens() -> None:
    """把未完成的流式行（回复与思考）补一个换行输出。"""
    with _write_lock:
        streams = list(_token_streams.values()) + list(_reasoning_streams.values())
        _token_streams.clear()
        _reasoning_streams.clear()
    for stream in streams:
        stream.flush()
