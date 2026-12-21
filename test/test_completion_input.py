"""readline 斜杠命令补全测试。"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from src.utils import completion_input
from src.utils.completion_input import _completer
from src.utils.slash_commands import SLASH_COMMANDS

# ---- 1. 补全候选 ----
check("/pl completes to /plan", _completer("/pl", 0) == "/plan", str(_completer("/pl", 0)))
check("out-of-range returns None", _completer("/pl", 1) is None)
check(
    "/ lists all commands",
    [_completer("/", i) for i in range(len(SLASH_COMMANDS))] == list(SLASH_COMMANDS),
    str([_completer("/", i) for i in range(len(SLASH_COMMANDS))]),
)
check("normal text no completion", _completer("hello", 0) is None)

# ---- 2. completing_input 透传 prompt / callable ----
with patch("builtins.input", return_value="hello") as mock:
    out = completion_input.completing_input("> ")
check("input value returned", out == "hello", repr(out))
check("prompt passed to input", mock.call_args.args[0] == "> ", str(mock.call_args))

with patch("builtins.input", return_value="x") as mock:
    out = completion_input.completing_input(lambda: "[PLAN]> ")
check("callable prompt evaluated", out == "x" and mock.call_args.args[0] == "[PLAN]> ", str(mock.call_args))

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
