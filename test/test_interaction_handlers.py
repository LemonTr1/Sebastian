"""可插拔审批/提问处理器测试（不依赖 TTY）。"""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from src.utils import interaction

try:
    seen = {}

    def confirm_handler(tool_name, tool_args=None, timeout=None, agent_name=None):
        seen["confirm"] = (tool_name, tool_args, timeout, agent_name)
        return True

    def question_handler(question, options=None, timeout=None):
        seen["question"] = (question, options, timeout)
        return {
            "status": "answered",
            "answer": "A",
            "selected_option": "A",
            "is_free_text": False,
            "error": None,
        }

    interaction.set_confirm_handler(confirm_handler)
    interaction.set_question_handler(question_handler)

    approved = interaction.terminal_confirm("bash", {"command": "ls"}, timeout=5, agent_name="Brain_Agent")
    check("confirm handler returns", approved is True)
    check("confirm handler receives args", seen["confirm"] == ("bash", {"command": "ls"}, 5, "Brain_Agent"), str(seen.get("confirm")))

    result = interaction.terminal_question("选一个", ["A", "B"], 10)
    check("question handler returns", result["status"] == "answered" and result["answer"] == "A", str(result))
    check("question handler receives args", seen["question"] == ("选一个", ["A", "B"], 10), str(seen.get("question")))
finally:
    interaction.set_confirm_handler(None)
    interaction.set_question_handler(None)

# 处理器清空后，非 TTY 环境应回到默认拒绝/不可用
with mock.patch.object(interaction, "terminal_ok", return_value=False):
    check("default confirm denies in non-tty", interaction.terminal_confirm("bash", {}) is False)
    check("default question unavailable in non-tty", interaction.terminal_question("?")["status"] == "unavailable")

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
