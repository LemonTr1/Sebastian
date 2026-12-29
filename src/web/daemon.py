"""Web 模式入口：前台启动 uvicorn，Ctrl+C 退出。"""
import uvicorn

def run_web(host: str = "127.0.0.1", port: int = 8000) -> None:
    """以 Web 模式启动 FastAPI 应用（阻塞当前进程）。"""
    uvicorn.run("src.web.app:app", host=host, port=port, log_level="info")
