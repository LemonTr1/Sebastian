"""console 输出测试：ANSI 清洗、Markdown 行渲染、流式缓冲。"""
import unittest
from unittest.mock import patch

from src.utils import console


class TestConsole(unittest.TestCase):
    def setUp(self):
        console._token_streams.clear()
        console._reasoning_streams.clear()
        # 测试断言纯文本；强制关闭颜色，避免在真实终端里跑测试时输出 ANSI
        self._color_patch = patch.object(console, "_color_enabled", return_value=False)
        self._color_patch.start()
        self.addCleanup(self._color_patch.stop)

    def test_emit_strips_ansi_by_default(self):
        with patch.object(console.typer, "echo") as echo:
            console.emit("\x1b[31mred\x1b[0m")
        echo.assert_called_once_with("red", nl=True)

    def test_emit_allows_trusted_ansi(self):
        with patch.object(console.typer, "echo") as echo:
            console.emit("\x1b[32mgreen\x1b[0m", allow_ansi=True)
        echo.assert_called_once_with("\x1b[32mgreen\x1b[0m", nl=True)

    def test_markdown_line_formatting(self):
        self.assertEqual(console._format_line("# Title"), "Title")
        self.assertEqual(console._format_line("**bold**"), "bold")
        self.assertEqual(console._format_line("- item"), "• item")
        self.assertEqual(console._format_line("> quote"), "│ quote")

    def test_markdown_code_fence_is_not_parsed_as_heading(self):
        stream = console.MarkdownStream("agent")
        with patch.object(console, "emit") as emit:
            stream.feed("```python\n# not a heading\n```\n")
        values = [c.args[0] for c in emit.call_args_list]
        self.assertIn("# not a heading", values)
        self.assertNotIn("not a heading", values)

    def test_reasoning_uses_markdown_formatting(self):
        with patch.object(console, "emit") as emit:
            console.emit_reasoning_token("agent", "- item\n## Title\n")
        values = [c.args[0] for c in emit.call_args_list]
        self.assertIn("• item", values)
        self.assertIn("Title", values)

    def test_emit_token_buffers_until_newline(self):
        with patch.object(console, "emit") as emit:
            console.emit_token("agent", "hel")
            console.emit_token("agent", "lo\nwor")
            emit.assert_called_once_with("hello", agent="agent", nl=True, allow_ansi=True)
            console.emit_token("agent", "ld\n")
        self.assertEqual(emit.call_args_list[-1].args[0], "world")

    def test_flush_tokens_outputs_partial_line(self):
        with patch.object(console.typer, "echo") as echo:
            console.emit_token("agent", "partial")
            console.flush_tokens()
        echo.assert_called_once_with("partial", nl=True)


if __name__ == "__main__":
    unittest.main()
