"""cron 调度、校验、队列与持久化测试。"""
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}: {name} {detail}")


from src.tools.tools_registry import get_tools_registry
from src.tools.toolkits import cron_job as cron_tools
from src.utils.cron_job_manager import CronJobManager, get_cron_job_manager


# ---------- 表达式校验 ----------
m = CronJobManager()
check("valid */5", m.validate_cron("*/5 * * * *") is None)
check("valid weekdays", m.validate_cron("0 9 * * 1-5") is None)
check("invalid field count", m.validate_cron("* * * *") is not None)
check("invalid */abc", m.validate_cron("*/abc * * * *") is not None)
check("invalid */0", m.validate_cron("*/0 * * * *") is not None)
check("invalid minute", m.validate_cron("60 * * * *") is not None)
check("invalid weekday", m.validate_cron("0 9 * * 7") is not None)


# ---------- 时间匹配（周一=1） ----------
monday = datetime(2026, 12, 21, 9, 0)
tuesday = datetime(2026, 12, 22, 9, 0)
check("monday matches 1", m.cron_matches("0 9 * * 1", monday))
check("monday does not match 2", not m.cron_matches("0 9 * * 2", monday))
check("tuesday matches 2", m.cron_matches("0 9 * * 2", tuesday))
check("weekday range 1-5", m.cron_matches("0 9 * * 1-5", monday))
check("dom/dow OR", m.cron_matches("0 9 21 * 3", monday))
check("minute mismatch", not m.cron_matches("5 9 * * *", monday))
check("month step starts at January", m.cron_matches("* * * */2 *", datetime(2026, 3, 1, 0, 0)))
check("month step skips February", not m.cron_matches("* * * */2 *", datetime(2026, 2, 1, 0, 0)))
check("dom step starts at 1", m.cron_matches("0 0 */2 * *", datetime(2026, 1, 3, 0, 0)))
check("dom step skips 2", not m.cron_matches("0 0 */2 * *", datetime(2026, 1, 2, 0, 0)))


# ---------- 队列消费 ----------
m.scheduled_jobs = {}
m.cron_queue = []
job = cron_tools.CronJob("cron_test", "* * * * *", "测试", False)
m.cron_queue.append(job)
check("pending true", m.has_pending_jobs())
check("consume returns job", m.consume_cron_queue() == [job])
check("consume clears queue", not m.has_pending_jobs())


# ---------- 工具注册 ----------
for name in ("schedule_job", "cancel_job", "list_jobs"):
    entry = get_tools_registry().get_tool(name)
    check(f"{name} registered as (func, schema)", bool(entry) and callable(entry[0]) and isinstance(entry[1], dict))
check("schedule_job is HITL", get_tools_registry().is_hitl_tool("schedule_job"))
check("cancel_job is HITL", get_tools_registry().is_hitl_tool("cancel_job"))
check("list_jobs is not HITL", not get_tools_registry().is_hitl_tool("list_jobs"))


# ---------- 工具调用 ----------
manager = get_cron_job_manager()
with manager.cron_lock:
    manager.scheduled_jobs.clear()
    manager.cron_queue.clear()

res = json.loads(cron_tools.schedule_job("*/5 * * * *", "检查构建"))
check("schedule success", res["success"] and res["job_id"].startswith("cron_"), str(res))
job_id = res["job_id"]
listed = json.loads(cron_tools.list_jobs())
check("list contains job", [j["id"] for j in listed["jobs"]] == [job_id], str(listed))

with manager.cron_lock:
    manager.cron_queue.append(manager.scheduled_jobs[job_id])
cancelled = json.loads(cron_tools.cancel_job(job_id))
check("cancel success", cancelled["success"], str(cancelled))
check("cancel removes queued trigger", not manager.has_pending_jobs())
check("cancel missing returns error", not json.loads(cron_tools.cancel_job(job_id))["success"])
check("empty prompt rejected", not json.loads(cron_tools.schedule_job("* * * * *", "  "))["success"])


# ---------- 持久化 ----------
with tempfile.TemporaryDirectory() as tmp:
    durable_path = Path(tmp) / "jobs.json"
    durable_path.write_text(json.dumps([
        {"id": "cron_1", "cron": "0 9 * * 1", "prompt": "周报", "durable": True},
        {"id": "cron_bad", "cron": "bad", "prompt": "x", "durable": True},
    ], ensure_ascii=False), encoding="utf-8")

    loaded = CronJobManager()
    with patch("src.utils.cron_job_manager.DURABLE_PATH", durable_path):
        loaded.load_durable_jobs()
    check("loads only valid durable job", list(loaded.scheduled_jobs) == ["cron_1"], str(loaded.scheduled_jobs))

    with patch("src.utils.cron_job_manager.DURABLE_PATH", durable_path):
        loaded.save_durable_jobs()
    saved = json.loads(durable_path.read_text(encoding="utf-8"))
    check("saves durable jobs", [j["id"] for j in saved] == ["cron_1"], str(saved))


print(f"\n===== {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
