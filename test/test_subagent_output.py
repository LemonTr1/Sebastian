"""终端噪音测试：子 Agent 的工具调用不打印，Brain 仍照常打印。"""
import sys
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from src.agent_runner import AgentRunner
from src.tools.tools_registry import get_tools_registry

SCHEMA = {
    "type": "function",
    "function": {
        "name": "silent_tool",
        "description": "test tool",
        "parameters": {"type": "object", "properties": {}},
    },
}


def silent_tool(description: str = ""):
    return json.dumps({"success": True})


get_tools_registry().register_tool("silent_tool", silent_tool, SCHEMA, hitl=False, for_agent="Quiet_Agent")
get_tools_registry().register_tool("silent_tool", silent_tool, SCHEMA, hitl=False, for_agent="Brain_Agent")

TC = {"id": "call_silent", "type": "function", "function": {"name": "silent_tool", "arguments": "{}"}}
TC_DESC = {
    "id": "call_silent_desc",
    "type": "function",
    "function": {"name": "silent_tool", "arguments": json.dumps({"description": "检查项目配置"})},
}


sub = AgentRunner.create_runner("Quiet_Agent", "test", get_tools_registry())
buf = io.StringIO()
with redirect_stdout(buf):
    sub._process_tool_calls([TC], sub.tool_map)
out = buf.getvalue()
check("subagent tool call silent", "[TOOL]" not in out, repr(out[:120]))

brain = AgentRunner.create_runner("Brain_Agent", "test", get_tools_registry())
buf2 = io.StringIO()
with redirect_stdout(buf2):
    brain._process_tool_calls([TC_DESC], brain.tool_map)
out2 = buf2.getvalue()
check("brain tool call printed", "[TOOL] 检查项目配置" in out2, repr(out2[:120]))

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
