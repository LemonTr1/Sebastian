"""测试 /cron、/background、/tools、/help 的输出辅助函数。"""
import io
import threading
import unittest
from contextlib import redirect_stdout
from dataclasses import dataclass
from unittest import mock

import cli


@dataclass
class _Job:
    id: str
    cron: str
    prompt: str
    durable: bool


class _FakeCron:
    def __init__(self, jobs):
        self.scheduled_jobs = {job.id: job for job in jobs}
        self.cron_lock = threading.RLock()


class _FakeBackground:
    def __init__(self, tasks):
        self.tasks = tasks

    def list_running_tasks(self):
        return self.tasks


class _FakeRegistry:
    def __init__(self):
        self.schema = {
            "type": "function",
            "function": {
                "name": "bash",
                "description": "## Bash Tool\n\n> 此工具需要用户确认\n\n**Use Bash only when no structured tool fits:**",
            },
        }

    def get_tools_for_agent(self, name):
        return [(lambda: None, self.schema)], {"bash"}

    def is_hitl_tool(self, name):
        return name == "bash"


class TestCliCommandOutput(unittest.TestCase):
    def _capture(self, func):
        buf = io.StringIO()
        with redirect_stdout(buf):
            func()
        return buf.getvalue()

    def test_print_cron_jobs(self):
        fake = _FakeCron([
            _Job("cron_1", "0 9 * * *", "每天早报", True),
            _Job("cron_2", "*/5 * * * *", "检查构建", False),
        ])
        with mock.patch.object(cli, "CRON_JOB_MANAGER", fake):
            out = self._capture(cli._print_cron_jobs)
        self.assertIn("定时任务（2）", out)
        self.assertIn("cron_1", out)
        self.assertIn("持久化", out)
        self.assertIn("一次性", out)

    def test_print_background_tasks(self):
        fake = _FakeBackground([
            {"bg_id": "bg_0001", "tool_name": "bash", "tool_args": {"command": "sleep 10"}}
        ])
        with mock.patch(
            "src.utils.background_task_manager.get_background_task_manager",
            return_value=fake,
        ):
            out = self._capture(cli._print_background_tasks)
        self.assertIn("后台任务（1）", out)
        self.assertIn("bg_0001", out)
        self.assertIn("bash", out)

    def test_print_agent_tools(self):
        fake = _FakeRegistry()
        with mock.patch("src.tools.tools_registry.get_tools_registry", return_value=fake):
            out = self._capture(cli._print_agent_tools)
        self.assertIn("主 Agent 可用工具（1）", out)
        self.assertIn("bash [HITL]", out)
        self.assertIn("Use Bash only when no structured tool fits", out)

    def test_print_help(self):
        out = self._capture(cli._print_help)
        for command in ("/cron", "/background", "/tools", "/help"):
            self.assertIn(command, out)

    def test_run_pending_cron_jobs_only_when_pending(self):
        class _Cron:
            def __init__(self, pending):
                self.pending = pending

            def has_pending_jobs(self):
                return self.pending

        with mock.patch.object(cli, "CRON_JOB_MANAGER", _Cron(False)), \
             mock.patch.object(cli, "run_agent") as run:
            cli._run_pending_cron_jobs()
            run.assert_not_called()

        with mock.patch.object(cli, "CRON_JOB_MANAGER", _Cron(True)), \
             mock.patch.object(cli, "run_agent") as run:
            cli._run_pending_cron_jobs()
            run.assert_called_once_with()

    def test_tool_summary_skips_headings_and_hitl_notice(self):
        text = "## Bash Tool\n\n> 此工具需要用户确认\n\n**Use Bash**"
        self.assertEqual(cli._tool_summary(text), "Use Bash")


if __name__ == "__main__":
    unittest.main()
