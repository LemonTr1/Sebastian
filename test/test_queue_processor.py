"""队列线程测试：仅 cron 唤醒 Brain；后台事件留在收件箱，等下一次用户轮次注入。"""
import sys
import io
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PASS, FAIL = [], []

def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from cli import _process_queues_once
from src.utils.agent_mode import AGENT_MODE, AgentMode
from src.tools.toolkits.cron_schedule import CRON_SCHEDULE
from src.hooks.hooks_registry import get_hooks_registry
from src.utils.wake_queue import BRAIN_OWNER, WAKE_QUEUE, WakeEvent


class FakeBrain:
    def __init__(self):
        self.inbox_id = BRAIN_OWNER
        self.calls = []
        self.mode_during = None

    def run_stream(self, task, on_token=None, on_reasoning=None):
        self.calls.append(task)
        self.mode_during = AGENT_MODE.get()
        WAKE_QUEUE.drain(self.inbox_id)
        if on_token:
            on_token("x")


def run_once(kinds, events):
    WAKE_QUEUE.clear()
    for kind in kinds:
        WAKE_QUEUE.enqueue(WakeEvent(BRAIN_OWNER, kind, f"{kind} content"))
    brain = FakeBrain()
    hooks = get_hooks_registry()
    buf = io.StringIO()
    with patch.object(hooks, "trigger_hooks", side_effect=lambda event, *a: events.append(event)), \
         patch("cli.ui_redraw.emit_token"), \
         redirect_stdout(buf):
        ok = _process_queues_once(brain)
    return ok, brain, buf.getvalue()


# ---- 1. 纯后台事件：不唤醒，事件留在收件箱 ----
AGENT_MODE.set(AgentMode.PLAN)
events = []
ok, brain, out = run_once(["background"], events)
check("background-only no wake", ok is False and brain.calls == [], f"{ok} {brain.calls}")
check("background-only keeps plan", AGENT_MODE.get() == AgentMode.PLAN)
check("background-only no stop hook", "Stop" not in events, str(events))
check("background-only silent on terminal", out.strip() == "", repr(out[:120]))
check("background-only stays pending", WAKE_QUEUE.has_pending(BRAIN_OWNER, "background"))

# ---- 2. cron 事件 + Plan：可见输出，运行期间切 BUILD，结束后恢复 ----
events = []
ok2, brain2, out2 = run_once(["cron"], events)
check("cron wakes brain", ok2 is True and brain2.calls == [None], f"{ok2} {brain2.calls}")
check("cron switches to build during run", brain2.mode_during == AgentMode.BUILD, str(brain2.mode_during))
check("cron restores plan after run", AGENT_MODE.get() == AgentMode.PLAN)
check("cron triggers stop hook", "Stop" in events, str(events))
check("cron prints divider", "-" * 60 in out2, repr(out2[:160]))
check("cron prints trigger line", "[cron trigger] cron content" in out2, repr(out2[:200]))
check("cron event drained", not WAKE_QUEUE.has_pending(BRAIN_OWNER, "cron"))

# ---- 3. 持锁二次检查为空：不调用模型 ----
WAKE_QUEUE.clear()
brain3 = FakeBrain()
events = []
buf = io.StringIO()
with patch.object(WAKE_QUEUE, "pending_kinds", side_effect=[{"cron"}, set()]), \
     patch.object(get_hooks_registry(), "trigger_hooks", side_effect=lambda event, *a: events.append(event)), \
     patch("cli.ui_redraw.emit_token"), \
     redirect_stdout(buf):
    ok3 = _process_queues_once(brain3)
out3 = buf.getvalue()
check("second check empty returns false", ok3 is False)
check("second check empty no model call", brain3.calls == [])
check("second check empty no stop hook", "Stop" not in events, str(events))
check("second check empty no output", out3.strip() == "", repr(out3[:120]))

# ---- 4. agent_lock 被占用：不等待、不调用 ----
WAKE_QUEUE.clear()
WAKE_QUEUE.enqueue(WakeEvent(BRAIN_OWNER, "cron", "content"))
brain4 = FakeBrain()
buf = io.StringIO()
CRON_SCHEDULE.agent_lock.acquire()
try:
    with patch("cli.ui_redraw.emit_token"), redirect_stdout(buf):
        ok4 = _process_queues_once(brain4)
finally:
    CRON_SCHEDULE.agent_lock.release()
out4 = buf.getvalue()
check("locked returns false", ok4 is False)
check("locked no model call", brain4.calls == [])
check("locked no output", out4.strip() == "", repr(out4[:120]))

# ---- 5. 空收件箱：不调用模型 ----
WAKE_QUEUE.clear()
brain5 = FakeBrain()
buf = io.StringIO()
with patch("cli.ui_redraw.emit_token"), redirect_stdout(buf):
    ok5 = _process_queues_once(brain5)
check("empty inbox returns false", ok5 is False)
check("empty inbox no model call", brain5.calls == [])

WAKE_QUEUE.clear()
AGENT_MODE.set(AgentMode.BUILD)

print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
