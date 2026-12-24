from src.logs.app_log import get_log
from src.tools.tools_registry import get_tools_registry
import threading
import random

logger = get_log()
TOOLS_REGISTRY = get_tools_registry()

class BackgroundTaskManager:
    background_tasks: dict[str, dict] = {} # bg_id -> dict(tool_args)
    background_lock = threading.Lock()

    def start_background_task(self, tool_name: str, tool_args: dict) -> str:
        """以守护线程方式启动一个后台任务，返回后台任务ID：bg_id"""
        with self.background_lock:
            # 随机生成一个唯一的bg_id
            while True:
                bg_id = f"bg_{random.randint(0, 9999):04d}"
                if bg_id not in self.background_tasks.keys():
                    break
            self.background_tasks[bg_id] = {"tool_name": tool_name, "tool_args": tool_args, "status": "running"}

        def worker():
            func = TOOLS_REGISTRY.get_tool_func(tool_name)
            try:
                result = func(**tool_args)
            except Exception as e:
                result = f"工具 {tool_name} 调用失败：{str(e)}"
                logger.error(f"后台任务 {bg_id} 调用工具 {tool_name} 失败，参数 {tool_args}，错误信息：{str(e)}")
            finally:
                # 无论是否成功，都更新任务状态为 completed
                with self.background_lock:
                    self.background_tasks[bg_id] = {"result": result, "status": "completed"}

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        logger.info(f"后台任务 {bg_id} 启动，工具 {tool_name}，参数 {tool_args}")
        return bg_id

    def list_running_tasks(self) -> list[dict]:
        """返回当前仍在运行的后台任务快照，供 CLI /background 使用。"""
        with self.background_lock:
            running = [
                {
                    "bg_id": bg_id,
                    "tool_name": task.get("tool_name", "unknown"),
                    "tool_args": dict(task.get("tool_args") or {}),
                }
                for bg_id, task in self.background_tasks.items()
                if task.get("status") == "running"
            ]
        return sorted(running, key=lambda item: item["bg_id"])

    def collect_background_results(self) -> list[str]:
        """收集所有已经完成的后台任务结果，调用时机：每轮AgentLoop开始"""
        with self.background_lock:
            # 收集所有已经完成的后台任务结果
            ready_bg_ids = [bg_id for bg_id, task in self.background_tasks.items() if task["status"] == "completed"]
        
        notifications: list[str] = []
        for bg_id in ready_bg_ids:
            with self.background_lock:
                task: dict = self.background_tasks.pop(bg_id)
                notifications.append(
                    f"<SYSTEM_REMINDER>{bg_id} 已完成，结果: {task['result']}</SYSTEM_REMINDER>"
                )
                logger.info(f"{bg_id} 已完成，结果: {task['result']}")
        
        return notifications

BACKGROUND_TASK_MANAGER = BackgroundTaskManager()

def get_background_task_manager() -> BackgroundTaskManager:
    return BACKGROUND_TASK_MANAGER

    






        

        

        
        