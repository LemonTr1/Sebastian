"""CLI 提示符与待处理审批/提问逻辑测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


import cli
from src.utils.agent_mode import AGENT_MODE

old_mode = AGENT_MODE.get()
try:
    AGENT_MODE.set(AGENT_MODE.BUILD)
    check("build prompt", cli._input_prompt() == "> ", cli._input_prompt())
    AGENT_MODE.set(AGENT_MODE.PLAN)
    check("plan prompt", cli._input_prompt() == "[PLAN]> ", cli._input_prompt())
    AGENT_MODE.set(AGENT_MODE.AUTO)
    check("yolo prompt", cli._input_prompt() == "[YOLO]> ", cli._input_prompt())
finally:
    AGENT_MODE.set(old_mode)

pending = cli._PendingInteraction("confirm", 1)
cli._PENDING = pending
check("confirm y consumed", cli._resolve_pending("y") is True)
check("confirm y result", pending.result is True)

pending = cli._PendingInteraction("confirm", 1)
cli._PENDING = pending
check("confirm invalid consumed", cli._resolve_pending("maybe") is True)
check("confirm invalid pending", cli._PENDING is pending)
check("confirm n", cli._resolve_pending("n") is True and pending.result is False)

pending = cli._PendingInteraction("question", 1, ["A", "B"])
cli._PENDING = pending
check("question option consumed", cli._resolve_pending("2") is True)
check("question option result", pending.result["selected_option"] == "B", str(pending.result))

pending = cli._PendingInteraction("question", 1, ["A"])
cli._PENDING = pending
check("question free text", cli._resolve_pending("自定义") is True)
check("question free text result", pending.result["is_free_text"] is True and pending.result["answer"] == "自定义", str(pending.result))

cli._PENDING = None
check("no pending passes through", cli._resolve_pending("hello") is False)

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
