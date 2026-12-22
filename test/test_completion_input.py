"""prompt_toolkit 斜杠命令补全测试（仅补全，非 TTY 回退 input）。"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from src.utils import completion_input
from src.utils.slash_commands import SLASH_COMMANDS

if completion_input._PT_AVAILABLE:
    from prompt_toolkit.document import Document

    completer = completion_input.SlashCommandCompleter()
    unique = list(completer.get_completions(Document("/pl", 3), None))
    check("completer unique", [c.text for c in unique] == ["/plan"], str([c.text for c in unique]))
    check("completer replaces whole prefix", unique and unique[0].start_position == -3,
          str(unique[0].start_position if unique else None))
    check("completer lists all", len(list(completer.get_completions(Document("/", 1), None))) == len(SLASH_COMMANDS))
    check("completer ignores normal text", list(completer.get_completions(Document("hello", 5), None)) == [])
else:
    print("SKIP: prompt_toolkit not installed")


# ---- Enter：唯一候选自动补全并提交 ----
def run_session(keys):
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import InMemoryHistory
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as pipe:
        pipe.send_text(keys)
        session = PromptSession(
            input=pipe,
            output=DummyOutput(),
            completer=completion_input.SlashCommandCompleter(),
            complete_while_typing=True,
            key_bindings=completion_input.build_key_bindings(),
            history=InMemoryHistory(),
        )
        return session.prompt("> ")


def session_result(keys):
    import threading
    out = []
    t = threading.Thread(target=lambda: out.append(run_session(keys)), daemon=True)
    t.start()
    t.join(timeout=5)
    return out[0] if out else None, t.is_alive()


if completion_input._PT_AVAILABLE:
    result, hung = session_result("/yo\r")
    check("unique prefix enter completes", result == "/yolo" and not hung, f"{result!r} hung={hung}")
    result, hung = session_result("/pl\r")
    check("unique prefix /pl completes", result == "/plan" and not hung, f"{result!r} hung={hung}")
    result, hung = session_result("hello\r")
    check("normal text enter submits", result == "hello" and not hung, f"{result!r} hung={hung}")

# ---- 非 TTY：回退普通 input ----
with patch.object(completion_input, "_is_tty", return_value=False), \
        patch("builtins.input", return_value="fallback") as mock:
    out = completion_input.completing_input("> ")
check("non-tty falls back to input", out == "fallback" and mock.called, repr(out))

# ---- TTY：走 prompt_toolkit 补全 ----
with patch.object(completion_input, "_is_tty", return_value=True), \
        patch.object(completion_input, "pt_prompt", return_value="hello") as mock:
    out = completion_input.completing_input("> ")
check("tty uses prompt_toolkit", out == "hello" and mock.called, repr(out))
if completion_input._PT_AVAILABLE:
    kwargs = mock.call_args.kwargs
    check("pt gets completer", isinstance(kwargs.get("completer"), completion_input.SlashCommandCompleter))
    check("pt completes while typing", kwargs.get("complete_while_typing") is True)

# ---- callable prompt ----
with patch.object(completion_input, "_is_tty", return_value=False), \
        patch("builtins.input", return_value="x") as mock:
    out = completion_input.completing_input(lambda: "[PLAN]> ")
check("callable prompt evaluated", out == "x" and mock.call_args.args[0] == "[PLAN]> ", str(mock.call_args))

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
