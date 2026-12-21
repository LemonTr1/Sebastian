"""斜杠命令匹配测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from src.utils.slash_commands import SLASH_COMMANDS, match_commands

check("slash lists all commands", match_commands("/") == list(SLASH_COMMANDS), str(match_commands("/")))
check("/pl unique", match_commands("/pl") == ["/plan"], str(match_commands("/pl")))
check("/model registered", "/model" in SLASH_COMMANDS, str(list(SLASH_COMMANDS)))
check("/mo unique", match_commands("/mo") == ["/model"], str(match_commands("/mo")))
check("/clear removed", "/clear" not in SLASH_COMMANDS, str(list(SLASH_COMMANDS)))
check("memory commands removed", not any(c.startswith("/memory") for c in SLASH_COMMANDS), str(list(SLASH_COMMANDS)))
check("non slash none", match_commands("plan") == [], str(match_commands("plan")))
check("case insensitive", match_commands("/PL") == ["/plan"], str(match_commands("/PL")))
check("trailing newline ignored", match_commands("/plan\n") == ["/plan"], str(match_commands("/plan\n")))
check("trailing spaces ignored", match_commands("/plan   ") == ["/plan"], str(match_commands("/plan   ")))

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
