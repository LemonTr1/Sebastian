# 本文件测试后台执行权限：主 Agent 可启动后台任务，子 Agent 只能同步执行且永远不能调用 agent 工具。
import json
import unittest
from pathlib import Path
from unittest import mock

from src.agent_runner import AgentRunner
from src.tools.toolkits.bash import bash
from src.tools.toolkits.subagent import SUB_AGENT_REGISTRY
from src.tools.tools_registry import get_tools_registry
from src.utils.agent_context import CURRENT_AGENT, current_agent_name

ROOT = Path(__file__).resolve().parent.parent


def _tool_call(name: str, arguments: str = "{}") -> dict:
    return {
        "id": "call_test",
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


class TestBashBackgroundPermission(unittest.TestCase):
    def setUp(self):
        self._token = CURRENT_AGENT.set("Brain_Agent")

    def tearDown(self):
        CURRENT_AGENT.reset(self._token)

    def test_main_agent_can_start_background_bash(self):
        with mock.patch(
            "src.tools.toolkits.bash.BACKGROUND_TASK_MANAGER.start_background_task",
            return_value="bg_0001",
        ) as start, mock.patch("src.tools.toolkits.bash.create_sandbox") as sandbox:
            payload = json.loads(bash("echo hi", "desc", background=True))

        self.assertTrue(payload["success"])
        self.assertEqual(payload["bg_id"], "bg_0001")
        start.assert_called_once()
        sandbox.assert_not_called()

    def test_subagent_background_bash_is_downgraded_to_sync(self):
        CURRENT_AGENT.set("Test_SubAgent")
        with mock.patch(
            "src.tools.toolkits.bash.BACKGROUND_TASK_MANAGER.start_background_task"
        ) as start, mock.patch("src.tools.toolkits.bash.create_sandbox") as sandbox:
            sandbox.return_value.run.return_value = {
                "success": True,
                "stdout": "ok",
                "stderr": "",
                "returncode": 0,
            }
            payload = json.loads(bash("echo hi", "desc", background=True))

        self.assertTrue(payload["success"])
        start.assert_not_called()
        sandbox.return_value.run.assert_called_once_with("echo hi")


class TestAgentToolPermission(unittest.TestCase):
    def setUp(self):
        self._token = CURRENT_AGENT.set("Brain_Agent")

    def tearDown(self):
        CURRENT_AGENT.reset(self._token)

    def test_subagent_agent_call_is_rejected(self):
        CURRENT_AGENT.set("Test_SubAgent")
        with mock.patch(
            "src.tools.toolkits.subagent.BACKGROUND_TASK_MANAGER.start_background_task"
        ) as start:
            payload = json.loads(
                SUB_AGENT_REGISTRY.agent("code-writer", "task", "desc", background=True)
            )

        self.assertFalse(payload["success"])
        self.assertIn("永远不允许", payload["error"])
        start.assert_not_called()

    def test_main_agent_can_dispatch_background_subagent(self):
        with mock.patch(
            "src.tools.toolkits.subagent.BACKGROUND_TASK_MANAGER.start_background_task",
            return_value="bg_0002",
        ) as start:
            payload = json.loads(
                SUB_AGENT_REGISTRY.agent("code-writer", "task", "desc", background=True)
            )

        self.assertTrue(payload["success"])
        self.assertEqual(payload["bg_id"], "bg_0002")
        start.assert_called_once()

    def test_subagent_runner_rejects_agent_even_if_misconfigured(self):
        runner = AgentRunner.create_runner("Guard_Test_Agent", "test", get_tools_registry())
        runner.tool_map["agent"] = {
            "func": lambda **_: self.fail("子 Agent 不应执行 agent 工具"),
            "schema": {
                "type": "function",
                "function": {"name": "agent", "parameters": {}},
            },
        }

        runner._process_tool_calls([_tool_call("agent")])

        payload = json.loads(runner.context[-1]["content"])
        self.assertIn("永远不允许", payload["error"])

    def test_agent_context_is_visible_and_restored_around_tool_call(self):
        runner = AgentRunner.create_runner("Context_Test_Agent", "test", get_tools_registry())
        seen = {}

        def probe():
            seen["agent"] = current_agent_name()
            return "ok"

        runner.tool_map["probe"] = {
            "func": probe,
            "schema": {
                "type": "function",
                "function": {"name": "probe", "parameters": {}},
            },
        }

        runner._process_tool_calls([_tool_call("probe")])

        self.assertEqual(seen["agent"], "Context_Test_Agent")
        self.assertEqual(current_agent_name(), "Brain_Agent")


class TestBackgroundPrompts(unittest.TestCase):
    def test_bash_prompt_documents_passive_collection_and_subagent_ban(self):
        text = (ROOT / "src" / "prompts" / "tools" / "bash.md").read_text(encoding="utf-8")
        self.assertIn("next AgentLoop turn", text)
        self.assertIn("new chat round", text)
        self.assertIn("Sub-agents must never use background execution", text)

    def test_agent_prompt_documents_passive_collection_and_nesting_ban(self):
        text = (ROOT / "src" / "prompts" / "tools" / "agent.md").read_text(encoding="utf-8")
        self.assertIn("next AgentLoop turn", text)
        self.assertIn("new chat round", text)
        self.assertIn("Sub-agents must never call this tool", text)

    def test_brain_system_prompt_asks_user_for_a_new_round(self):
        from src.agents.brain_agent import build_brain_instructions

        text = build_brain_instructions()
        self.assertIn("下一轮 AgentLoop", text)
        self.assertIn("请再发一条消息开启新一轮对话", text)
        self.assertIn("子 Agent 永远不允许使用后台机制", text)


if __name__ == "__main__":
    unittest.main()
