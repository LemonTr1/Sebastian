import json
import random
from dataclasses import asdict

from src.logs.app_log import get_log
from src.tools.tools_registry import get_tools_registry
from src.utils.cron_job_manager import CronJob, get_cron_job_manager
from src.utils.load_prompt import get_prompt_loader

logger = get_log()
CRON_JOB_MANAGER = get_cron_job_manager()


def schedule_job(cron: str, prompt: str, durable: bool = False) -> str:
    """注册一个新的定时任务"""
    cron = str(cron or "").strip()
    prompt = str(prompt or "").strip()
    if not prompt:
        return json.dumps({"success": False, "error": "prompt 不能为空"}, ensure_ascii=False)

    err = CRON_JOB_MANAGER.validate_cron(cron)
    if err:
        return json.dumps({"success": False, "error": err}, ensure_ascii=False)

    with CRON_JOB_MANAGER.cron_lock:
        if len(CRON_JOB_MANAGER.scheduled_jobs) >= CRON_JOB_MANAGER.max_jobs:
            return json.dumps({
                "success": False,
                "error": f"定时任务数量已达上限 {CRON_JOB_MANAGER.max_jobs}",
            }, ensure_ascii=False)

        while True:
            job_id = f"cron_{random.randint(0, 999999):06d}"
            if job_id not in CRON_JOB_MANAGER.scheduled_jobs:
                break

        job = CronJob(job_id, cron, prompt, durable)
        CRON_JOB_MANAGER.scheduled_jobs[job.id] = job

    if job.durable:
        CRON_JOB_MANAGER.save_durable_jobs()

    logger.info(f"[Cron] 定时任务 {job.id}: {job.prompt} 已注册")
    return json.dumps({
        "success": True,
        "summary": f"定时任务 {job.id}: {job.prompt} 已注册",
        "job_id": job.id,
    }, ensure_ascii=False)


def cancel_job(job_id: str) -> str:
    """取消一个定时任务（同时移除尚未消费的触发）"""
    with CRON_JOB_MANAGER.cron_lock:
        job = CRON_JOB_MANAGER.scheduled_jobs.pop(job_id, None)
        if job:
            CRON_JOB_MANAGER.cron_queue[:] = [
                queued for queued in CRON_JOB_MANAGER.cron_queue if queued.id != job_id
            ]

    if not job:
        return json.dumps({"success": False, "error": f"定时任务 {job_id} 不存在"}, ensure_ascii=False)

    if job.durable:
        CRON_JOB_MANAGER.save_durable_jobs()

    logger.info(f"[Cron] 定时任务 {job_id}: {job.prompt} 已取消")
    return json.dumps({
        "success": True,
        "summary": f"定时任务 {job_id}: {job.prompt} 已取消",
    }, ensure_ascii=False)


def list_jobs() -> str:
    """列出所有定时任务"""
    with CRON_JOB_MANAGER.cron_lock:
        jobs = [asdict(job) for job in CRON_JOB_MANAGER.scheduled_jobs.values()]

    return json.dumps({
        "success": True,
        "summary": f"当前定时任务数量: {len(jobs)}",
        "jobs": jobs,
    }, ensure_ascii=False)


SCHEDULE_JOB_SCHEMA = {
    "type": "function",
    "function": {
        "name": "schedule_job",
        "description": get_prompt_loader().load_tool_manual("schedule_job"),
        "parameters": {
            "type": "object",
            "properties": {
                "cron": {"type": "string", "description": "五段 cron 表达式：分钟 小时 日 月 星期"},
                "prompt": {"type": "string", "description": "触发时注入给 Agent 的消息"},
                "durable": {"type": "boolean", "description": "是否持久化存储，默认 False"},
            },
            "required": ["cron", "prompt"],
        },
    },
}

CANCEL_JOB_SCHEMA = {
    "type": "function",
    "function": {
        "name": "cancel_job",
        "description": get_prompt_loader().load_tool_manual("cancel_job"),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "定时任务的 ID，如 cron_000123"},
            },
            "required": ["job_id"],
        },
    },
}

LIST_JOBS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "list_jobs",
        "description": get_prompt_loader().load_tool_manual("list_jobs"),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
}

# 给 Brain_Agent 注册定时任务工具；注册与取消需要人工审批
get_tools_registry().register_tool(
    "schedule_job", schedule_job, SCHEDULE_JOB_SCHEMA, hitl=True, for_agent="Brain_Agent",
)
get_tools_registry().register_tool(
    "cancel_job", cancel_job, CANCEL_JOB_SCHEMA, hitl=True, for_agent="Brain_Agent",
)
get_tools_registry().register_tool(
    "list_jobs", list_jobs, LIST_JOBS_SCHEMA, for_agent="Brain_Agent",
)
