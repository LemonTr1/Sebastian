"""会话崩溃保存：tool_call 契约修复、原子写入与上下文检查点回调。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cli
from src.agent_runner import AgentRunner


def _tool_call(call_id: str | None = "call_1") -> dict:
    call = {
        "type": "function",
        "function": {"name": "bash", "arguments": "{}"},
    }
    if call_id:
        call["id"] = call_id
    return call


class TestRepairToolCallContract(unittest.TestCase):
    def test_fill_missing_response_before_next_user(self):
        context = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": None, "tool_calls": [_tool_call("a"), _tool_call("b")]},
            {"role": "tool", "tool_call_id": "a", "content": "ok"},
            {"role": "user", "content": "next"},
        ]

        repaired = cli._repair_tool_call_contract(context)

        self.assertEqual(
            [m["role"] for m in repaired],
            ["user", "assistant", "tool", "tool", "user"],
        )
        self.assertEqual(repaired[2]["tool_call_id"], "a")
        self.assertEqual(repaired[3]["tool_call_id"], "b")
        self.assertEqual(repaired[3]["content"], cli.INTERRUPTED_TOOL_RESULT)

    def test_fill_tail_tool_calls(self):
        context = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": None, "tool_calls": [_tool_call("a")]},
        ]

        repaired = cli._repair_tool_call_contract(context)

        self.assertEqual(len(repaired), 3)
        self.assertEqual(repaired[-1]["role"], "tool")
        self.assertEqual(repaired[-1]["tool_call_id"], "a")

    def test_drop_orphan_tool_message(self):
        context = [
            {"role": "user", "content": "hi"},
            {"role": "tool", "tool_call_id": "ghost", "content": "x"},
            {"role": "assistant", "content": "hello"},
        ]

        repaired = cli._repair_tool_call_contract(context)

        self.assertEqual([m["role"] for m in repaired], ["user", "assistant"])

    def test_assign_missing_tool_call_id(self):
        context = [{"role": "assistant", "content": None, "tool_calls": [_tool_call(None)]}]

        repaired = cli._repair_tool_call_contract(context)

        self.assertEqual(len(repaired), 2)
        self.assertTrue(repaired[1]["tool_call_id"].startswith("call_restore_"))
        self.assertEqual(repaired[1]["content"], cli.INTERRUPTED_TOOL_RESULT)


class TestSessionWriter(unittest.TestCase):
    def test_write_skips_system_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cli, "AGENT_SESSION_DIR", Path(tmp)):
                cli._write_session_file(
                    [
                        {"role": "system", "content": "sys"},
                        {"role": "user", "content": "你好"},
                    ],
                    "session-1",
                )

                session_file = Path(tmp) / "session-1.jsonl"
                lines = session_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 1)
                self.assertEqual(json.loads(lines[0])["content"], "你好")

                leftovers = [p.name for p in Path(tmp).iterdir() if p.name.endswith(".tmp")]
                self.assertEqual(leftovers, [])


class TestAgentRunnerContextListener(unittest.TestCase):
    def _runner(self) -> AgentRunner:
        runner = AgentRunner.__new__(AgentRunner)
        runner.name = "Test_Agent"
        runner.on_context_change = None
        return runner

    def test_notify_calls_listener(self):
        runner = self._runner()
        calls = []
        runner.set_context_listener(lambda: calls.append(1))

        runner._notify_context_change()

        self.assertEqual(calls, [1])

    def test_listener_error_is_swallowed(self):
        runner = self._runner()

        def boom():
            raise RuntimeError("disk full")

        runner.set_context_listener(boom)

        runner._notify_context_change()  # 不应抛出，AgentLoop 必须继续


if __name__ == "__main__":
    unittest.main()
