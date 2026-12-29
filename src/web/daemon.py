"""Web 模式入口：前台启动 uvicorn，Ctrl+C 退出。"""
import uvicorn

from src.utils.cron_job_manager import get_cron_job_manager
from src.web.service.run_manager import RUN_MANAGER
from src.web.service.web_session import sync_web_sessions


def run_web(host: str = "127.0.0.1", port: int = 8000) -> None:
    """以 Web 模式启动 FastAPI 应用（阻塞当前进程）。"""
    sync_web_sessions()
    get_cron_job_manager().start_scheduler()
    RUN_MANAGER.start_cron_worker()
    uvicorn.run("src.web.app:app", host=host, port=port, log_level="info")
