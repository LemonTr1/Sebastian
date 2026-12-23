import json
from src.logs.app_log import get_log
from src.sandbox import create_sandbox
from src.tools.tools_registry import get_tools_registry
from src.utils.load_prompt import get_prompt_loader
from src.utils.background_task_manager import get_background_task_manager
from src.utils.agent_context import is_subagent_context

TIMEOUT = 180
BACKGROUND_TASK_MANAGER = get_background_task_manager()
logger = get_log()

def bash(command: str, description: str, background: bool = False) -> str:
    """执行bash命令"""
    #子 Agent 永远不允许使用后台机制，background=True 自动降级为同步执行
    if background and is_subagent_context():
        logger.warning("子 Agent 不允许后台执行 bash，已降级为同步执行")
        background = False

    if background:
        bg_id = BACKGROUND_TASK_MANAGER.start_background_task("bash", {"command": command, "description": description})
        return json.dumps({
            "success": True,
            "bg_id": bg_id,
            "summary": f"后台任务已启动"
        }, ensure_ascii=False)

    try:
        sandbox = create_sandbox()
        result = sandbox.run(command)
        return json.dumps(
            {
                "success": result["success"],
                "stdout": result["stdout"],
                "stderr": result["stderr"],
                "returncode": result["returncode"]
            },
            ensure_ascii=False
        )
    except RuntimeError as e:
        logger.error(f"沙箱无法使用：{str(e)}")
        return json.dumps({
            "success": False,
            "error": f"沙箱无法使用：{str(e)}",
        }, ensure_ascii=False)
    except FileNotFoundError as e:
        logger.error(f"沙箱配置文件加载失败：{str(e)}")
        return json.dumps({
            "success": False,
            "error": f"沙箱配置文件加载失败：{str(e)}",
        }, ensure_ascii=False)
    except json.JSONDecodeError as e:
        logger.error(f"沙箱配置文件解析失败：{str(e)}")
        return json.dumps({
            "success": False,
            "error": f"沙箱配置文件解析失败：{str(e)}",
        }, ensure_ascii=False)
    except Exception as e:
        logger.error(f"沙箱初始化失败：{str(e)}")
        return json.dumps({
            "success": False,
            "error": f"沙箱初始化失败: {str(e)}",
        }, ensure_ascii=False)


BASH_SCHEMA = {
    "type": "function",
    "function": {
        "name": "bash",
        "description": get_prompt_loader().load_tool_manual("bash"),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "执行的命令或代码"},
                "description": {"type": "string", "description": "用自然语言描述本次调用要做什么，会显示在终端"},
                "background": {"type": "boolean", "description": "是否在后台执行；仅主 Agent 可用，子 Agent 会自动降级为同步。后台结果在下一轮 AgentLoop 开始时被动注入，默认False"},
            },
            "required": ["command", "description"],
        },
    },
}

#注册工具
get_tools_registry().register_tool("bash", bash, BASH_SCHEMA, hitl=True, for_agent="Brain_Agent")
