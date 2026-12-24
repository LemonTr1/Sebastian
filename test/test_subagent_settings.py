"""测试子代理配置从 settings.json 的 agents.subagents 加载、禁用与默认配置复制。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import src.tools.toolkits.subagent as subagent_module
from src.tools.toolkits.subagent import SubAgentRegistry

ROOT = Path(__file__).resolve().parent.parent


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class SubAgentSettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="seb-subagent-test-"))
        self.user = self.tmp / ".settings.json"
        self.default = self.tmp / "settings.json"

    def _parse(self, data):
        _write(self.user, data)
        registry = SubAgentRegistry.__new__(SubAgentRegistry)
        registry.subagent_meta = {}
        registry._parse_settings(str(self.user))
        return registry

    def test_loads_enabled_subagent(self):
        registry = self._parse({
            "agents": {
                "enabled": True,
                "subagents": [{
                    "name": " CodeWriter ",
                    "enabled": True,
                    "tools": ["Read", "Edit"],
                    "description": "写代码",
                    "prompt": "你是 CodeWriter",
                }],
            }
        })
        self.assertEqual(set(registry.subagent_meta), {"CodeWriter"})
        item = registry.subagent_meta["CodeWriter"]
        self.assertEqual(item["tools"], ["Read", "Edit"])
        self.assertEqual(item["description"], "写代码")
        self.assertEqual(item["prompt"], "你是 CodeWriter")

    def test_skips_disabled_and_invalid_entries(self):
        registry = self._parse({
            "agents": {
                "enabled": True,
                "subagents": [
                    {"name": "disabled", "enabled": False, "prompt": "x"},
                    {},
                    {"name": "   ", "prompt": "x"},
                    {"name": "valid", "prompt": "ok"},
                ],
            }
        })
        self.assertEqual(set(registry.subagent_meta), {"valid"})

    def test_disabled_agents_loads_nothing(self):
        registry = self._parse({
            "agents": {"enabled": False, "subagents": [{"name": "ignored", "prompt": "p"}]}
        })
        self.assertEqual(registry.subagent_meta, {})

    def test_load_all_copies_default_when_user_file_missing(self):
        _write(self.default, {
            "agents": {"enabled": True, "subagents": [{"name": "copied", "prompt": "p"}]}
        })
        with mock.patch.object(subagent_module, "SUBAGENTS_SETTINGS", self.user), \
             mock.patch.object(subagent_module, "DEFAULT_SETTINGS", self.default):
            registry = SubAgentRegistry()
        self.assertTrue(self.user.is_file())
        self.assertEqual(set(registry.subagent_meta), {"copied"})

    def test_load_all_uses_existing_user_file(self):
        _write(self.user, {
            "agents": {"enabled": True, "subagents": [{"name": "user", "prompt": "p"}]}
        })
        _write(self.default, {
            "agents": {"enabled": True, "subagents": [{"name": "default", "prompt": "p"}]}
        })
        with mock.patch.object(subagent_module, "SUBAGENTS_SETTINGS", self.user), \
             mock.patch.object(subagent_module, "DEFAULT_SETTINGS", self.default):
            registry = SubAgentRegistry()
        self.assertEqual(set(registry.subagent_meta), {"user"})

    def test_invalid_json_loads_nothing(self):
        self.user.write_text("{not-json", encoding="utf-8")
        registry = SubAgentRegistry.__new__(SubAgentRegistry)
        registry.subagent_meta = {}
        registry._parse_settings(str(self.user))
        self.assertEqual(registry.subagent_meta, {})

    def test_builtin_settings_contains_all_moved_prompts(self):
        data = json.loads((ROOT / "src" / "settings.json").read_text(encoding="utf-8"))
        subagents = data["agents"]["subagents"]
        names = {item["name"] for item in subagents}
        self.assertEqual(
            names,
            {"code-reviewer", "code-writer", "plan-agent", "test-runner", "web-search-agent"},
        )
        for item in subagents:
            self.assertTrue(item["prompt"].strip(), item["name"])
            self.assertTrue(item["tools"], item["name"])


if __name__ == "__main__":
    unittest.main()
