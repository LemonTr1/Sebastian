"""
    cron表达式:
    语法: 分钟 小时 日  月  星期
    示例:  0   0   0   *   *   # 每天凌晨0点触发

    注意：当日和星期同时被约束的时候，任一匹配即触发（OR关系），例如‘0 9 15 * 1’
    表示“每月15日9点触发，或每周一9点触发”，而不是“每月15日且周一才触发”

    其他实例：
    */5 * * * *    → 每 5 分钟
    */10 * * * *   → 每 10 分钟
    0 */2 * * *    → 每 2 小时（在第 0 分）
    * * * */2 *    → 每隔 2 个月
    * * * * */2    → 每周的周几里，每隔 2 天（周日、周二、周四、周六）

    0,30 * * * *      # 每小时的第 0 分和第 30 分
    0 9,18 * * *      # 每天 9:00 和 18:00
    0 0 1,15 * *      # 每月 1 号和 15 号的 0 点
    0 9 * * 1,3,5     # 每周一、三、五的 9:00

    0 9-18 * * *      # 9:00 到 18:00 每个整点（含 9 点和 18 点，共 10 次）
    0 9-17 * * 1-5    # 工作日的 9:00 到 17:00 每个整点
    30 8 * * 1-5      # 工作日 8:30
    0 0 1-7 * *       # 每月 1 号到 7 号
"""
from dataclasses import asdict, dataclass
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import typer

from src.logs.app_log import get_log

DURABLE_PATH = Path.home() / ".sebastian" / ".scheduled_jobs.json"
logger = get_log()


@dataclass
class CronJob:
    id: str
    cron: str          # cron表达式
    prompt: str        # 触发时注入给Agent的消息
    durable: bool      # 是否持久化存储


class CronJobManager:
    max_jobs: int = 50  # 最大可设置的定时任务数量

    def __init__(self):
        self.scheduled_jobs: dict[str, CronJob] = {}
        self.cron_queue: list[CronJob] = []  # 消费者队列
        # RLock：save_durable_jobs 可能在调度线程已持锁时被调用
        self.cron_lock = threading.RLock()
        self.agent_lock = threading.Lock()
        self._last_fired: dict[str, str] = {}  # job_id -> "YYYY-MM-DD HH:MM"
        self._scheduler_started = False
        self._start_lock = threading.Lock()

    @staticmethod
    def _cron_field_matches(field: str, value: int, low: int = 0) -> bool:
        """判断cron表达式单个字段是否匹配当前时间"""
        if field == "*":
            return True
        if field.startswith("*/"):
            step = int(field[2:])
            return step > 0 and (value - low) % step == 0
        if "," in field:
            return any(
                CronJobManager._cron_field_matches(f.strip(), value, low)
                for f in field.split(",")
            )
        if "-" in field:
            low_bound, high_bound = field.split("-")
            return int(low_bound) <= value <= int(high_bound)
        return value == int(field)

    def cron_matches(self, cron_expr: str, dt: datetime) -> bool:
        """判断当前时间是否匹配cron表达式"""
        fields = cron_expr.strip().split()
        if len(fields) != 5:
            return False
        minute, hour, day_of_month, month, day_of_week = fields

        # 分钟、小时和月必须全部匹配
        if not (
            self._cron_field_matches(minute, dt.minute, 0)
            and self._cron_field_matches(hour, dt.hour, 0)
            and self._cron_field_matches(month, dt.month, 1)
        ):
            return False

        # 标准cron中周日=0，而Python weekday()周一=0
        weekday = (dt.weekday() + 1) % 7

        if day_of_month == "*" and day_of_week == "*":
            return True
        if day_of_month == "*":
            return self._cron_field_matches(day_of_week, weekday, 0)
        if day_of_week == "*":
            return self._cron_field_matches(day_of_month, dt.day, 1)
        # 两者都被约束时任一匹配即可（OR）
        return (
            self._cron_field_matches(day_of_week, weekday, 0)
            or self._cron_field_matches(day_of_month, dt.day, 1)
        )

    def _validate_cron_field(self, field: str, index: int, low: int, high: int) -> str | None:
        """校验单个cron表达式字段是否符合语法规范"""
        if field == "*":
            return None

        if field.startswith("*/"):
            step_str = field[2:]
            if not step_str.isdigit():
                return f"Invalid step {field} for field {index}"
            step = int(step_str)
            if step <= 0 or step > high:
                return f"Step must be in 1-{high}: {field} for field {index}"
            return None

        if "," in field:
            for part in field.split(","):
                err = self._validate_cron_field(part.strip(), index, low, high)
                if err:
                    return err
            return None

        if "-" in field:
            parts = field.split("-")
            if len(parts) != 2:
                return f"Invalid range format {field} for field {index}"
            if not parts[0].isdigit() or not parts[1].isdigit():
                return f"Invalid range value: {field} for field {index}"
            a, b = int(parts[0]), int(parts[1])
            if a < low or a > high or b < low or b > high:
                return f"Range {field} out of bounds [{low}, {high}] for field {index}"
            if a > b:
                return f"Range start > end: {field} for field {index}"
            return None

        if not field.isdigit():
            return f"Invalid field {field} for field {index}"

        val = int(field)
        if val < low or val > high:
            return f"Value {val} out of bounds [{low}, {high}] for field {index}"
        return None

    def validate_cron(self, cron_expr: str) -> str | None:
        """校验cron表达式合法性，返回错误信息或None"""
        fields = cron_expr.strip().split()
        if len(fields) != 5:
            return f"Invalid cron expression format, expected 5 fields, got {len(fields)}"

        bounds = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]
        names = ["minute", "hour", "day_of_month", "month", "day_of_week"]

        for i, (field, (low, high), name) in enumerate(zip(fields, bounds, names)):
            err = self._validate_cron_field(field, i, low, high)
            if err:
                return f"{name}: {err}"
        return None

    def has_pending_jobs(self) -> bool:
        """判断是否有待处理的定时任务"""
        with self.cron_lock:
            return bool(self.cron_queue)

    def save_durable_jobs(self):
        """持久化定时任务（锁内快照，锁外写文件）"""
        with self.cron_lock:
            durable = [asdict(job) for job in self.scheduled_jobs.values() if job.durable]

        DURABLE_PATH.parent.mkdir(parents=True, exist_ok=True)
        DURABLE_PATH.write_text(
            json.dumps(durable, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def load_durable_jobs(self):
        """从文件加载持久化定时任务到内存"""
        if not DURABLE_PATH.exists():
            return

        try:
            jobs = json.loads(DURABLE_PATH.read_text(encoding="utf-8"))
            if not isinstance(jobs, list):
                raise ValueError("durable jobs file must contain a list")
        except Exception as e:
            logger.error(f"[Cron] Error reading durable jobs: {e}")
            return

        loaded = 0
        with self.cron_lock:
            for item in jobs:
                try:
                    job = CronJob(**item)
                    if not isinstance(job.cron, str) or not isinstance(job.prompt, str):
                        raise ValueError("cron/prompt must be strings")
                except (TypeError, ValueError) as e:
                    logger.error(f"[Cron] Skipping malformed job {item!r}: {e}")
                    continue

                err = self.validate_cron(job.cron)
                if err:
                    typer.echo(typer.style(
                        f"\n[Cron] Skipping invalid cron expression for job {job.id}: {err}",
                        fg=typer.colors.RED,
                        bold=True,
                    ))
                    logger.error(f"[Cron] Skipping invalid cron expression for job {job.id}: {err}")
                    continue

                self.scheduled_jobs[job.id] = job
                loaded += 1

        if loaded:
            typer.echo(typer.style(
                f"\n[Cron] Loaded {loaded} valid job(s) successfully",
                fg=typer.colors.GREEN,
                bold=True,
            ))
            logger.info(f"[Cron] Loaded {loaded} valid job(s) successfully")

    def consume_cron_queue(self) -> list[CronJob]:
        """消费定时任务队列中的任务"""
        with self.cron_lock:
            fired_jobs = list(self.cron_queue)
            self.cron_queue.clear()
        return fired_jobs

    def cron_scheduler_loop(self):
        """定时任务守护线程循环"""
        while True:
            time.sleep(1)
            now = datetime.now()
            minute_marker = now.strftime("%Y-%m-%d %H:%M")
            with self.cron_lock:
                for job in list(self.scheduled_jobs.values()):
                    try:
                        if self.cron_matches(job.cron, now):
                            if self._last_fired.get(job.id) != minute_marker:
                                self.cron_queue.append(job)
                                self._last_fired[job.id] = minute_marker
                                logger.info(f"[Cron] 定时任务 {job.id}: {job.prompt} 已触发")
                            if not job.durable:
                                self.scheduled_jobs.pop(job.id, None)
                                self._last_fired.pop(job.id, None)
                    except Exception as e:
                        logger.error(f"[Cron] Error processing job {job.id}: {e}")

    def start_scheduler(self):
        """幂等启动调度线程，并恢复持久化任务"""
        with self._start_lock:
            if self._scheduler_started:
                return
            self._scheduler_started = True

        self.load_durable_jobs()
        threading.Thread(target=self.cron_scheduler_loop, daemon=True).start()


CRON_JOB_MANAGER = CronJobManager()


def get_cron_job_manager():
    return CRON_JOB_MANAGER
