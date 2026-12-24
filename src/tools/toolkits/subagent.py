import typer
import json
from pathlib import Path
from typing import List, Optional, NamedTuple
from src.logs.app_log import get_log
from src.tools.tools_registry import get_tools_registry
from src.utils.load_prompt import get_prompt_loader
from src.utils.exceptions import SubAgentRuntimeException
from src.utils.background_task_manager import get_background_task_manager
from src.utils.agent_context import is_subagent_context

BACKGROUND_TASK_MANAGER = get_background_task_manager()
logger = get_log()

#自定义子代理配置文件
SUBAGENTS_SETTINGS = Path.home() / ".sebastian" / ".settings.json"
DEFAULT_SETTINGS = Path(__file__).parent.parent.parent / "settings.json"

class SubAgentConfig(NamedTuple):
    name: Optional[str] 
    description: Optional[str] 
    tools: List[str] 
    prompt: str 

class SubAgentRegistry:
    def __init__(self):
        self.subagent_settings = SUBAGENTS_SETTINGS
        self.subagent_meta: dict[str, dict] = {}
        self._load_all()

    def _parse_settings(self, file_name: str):
        """
        解析 settings.json文件，提取子代理配置。

        Args:
            file_name: 文件路径
        """
        try:
            with open(file_name, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError:
            logger.error(f"无法解析{file_name}中的子代理配置，内容不是有效的JSON格式")
            typer.echo(typer.style(f"无法解析{file_name}中的子代理配置 ，内容不是有效的JSON格式", fg=typer.colors.RED, bold=True))
            return
        except Exception as e:
            logger.error(f"无法解析{file_name}中的子代理配置，发生未知错误：{e}")
            typer.echo(typer.style(f"无法解析{file_name}中的子代理配置 ，发生未知错误：{e}", fg=typer.colors.RED, bold=True))
            return 

        if not isinstance(data, dict):
            logger.error(f"{file_name} 顶层不是 JSON 对象，跳过子代理配置")
            return

        agents = data.get("agents", {})
        if not isinstance(agents, dict):
            logger.error(f"{file_name} 中的 agents 不是对象，跳过子代理配置")
            return

        #检查是否启用了子代理功能
        enabled: bool = agents.get("enabled", False)
        if not enabled:
            logger.info(f"未启用子代理功能，跳过解析{file_name}")
            return 
        
        subagents: list[dict] = agents.get("subagents", [])
        if not subagents:
            logger.info(f"未找到有效子代理配置，跳过解析{file_name}")
            return 

        for subagent in subagents:
            if not isinstance(subagent, dict):
                logger.warning(f"{file_name} 中存在非对象的子代理配置，已跳过")
                continue
            #支持单条子代理禁用
            if not subagent.get("enabled", True):
                continue
            name = str(subagent.get("name", "")).strip()
            if not name:
                logger.warning(f"{file_name} 中存在缺少 name 的子代理配置，已跳过")
                continue
            description = subagent.get("description", "(No description provided.)")
            tools = subagent.get("tools", [])
            prompt = subagent.get("prompt", "You are a helpful assistant.Finish the task as soon as possible.")
            self.subagent_meta[name] = {
                "name": name,
                "description": description,
                "tools": tools,
                "prompt": prompt
            }


    def _load_all(self):
        """
            从settings.json文件中加载所有子代理的信息，类建立时完成：
            self.subagent_meta = {
                "subagent_name1": {
                    "name": "subagent_name1",
                    "description": "子代理描述",
                    "tools": [],
                    "prompt": "子代理的system prompt"
                },
                "subagent_name2": {
                    ...
                }
            }
        """
        #如果settings.json文件不存在，使用默认的配置
        if not self.subagent_settings.is_file():
            try:
                self.subagent_settings.parent.mkdir(parents=True, exist_ok=True)
                with self.subagent_settings.open("w", encoding="utf-8") as f:
                    f.write(Path(DEFAULT_SETTINGS).read_text(encoding="utf-8"))
            except Exception as e:
                logger.error(f"无法创建{self.subagent_settings}，发生错误：{e}")
                typer.echo(typer.style(f"无法创建{self.subagent_settings}，发生错误：{e}", fg=typer.colors.RED, bold=True))
                return
        # 解析settings.json文件并加载子代理信息到self.subagent_meta 
        self._parse_settings(self.subagent_settings)


    def describe_available(self) -> str:
        """给主Agent描述所有可用的子代理"""
        if not self.subagent_meta:
            return "(no subagents available)"
        lines = []
        for name in sorted(self.subagent_meta):
            description = self.subagent_meta[name].get("description")
            tools = self.subagent_meta[name].get("tools")
            lines.append(f"- {name}: {description} (可用工具: {', '.join(tools) if tools else 'None'})")
        return "\n".join(lines)

    def agent(self, agent_name: str, task: str, description: str = "", background: bool = False) -> str:
        """主Agent用于调度子Agent的工具"""
        #子 Agent 永远不允许嵌套调度，无论同步还是后台
        if is_subagent_context():
            logger.warning("子 Agent 尝试调用 agent 工具，已拒绝")
            return json.dumps({
                "success": False,
                "error": "子 Agent 永远不允许调用 agent 工具，禁止嵌套调度。"
            }, ensure_ascii=False)

        if background:
            bg_id = BACKGROUND_TASK_MANAGER.start_background_task("agent", {"agent_name": agent_name, "task": task, "description": description})
            return json.dumps({
                "success": True,
                "bg_id": bg_id,
                "summary": f"后台任务已启动"
            }, ensure_ascii=False)

        try:
            #先给子Agent动态注册工具
            for tool in self.subagent_meta[agent_name].get("tools", []):
                tool = tool.lower()
                #绝不允许子Agent可以嵌套调用子Agent工具或主Agent工具
                if tool in ["agent", "schedule_job", "cancel_job", "list_jobs", "todo", "question"]: continue
                # 子 Agent 内部工具不逐个审批；安全边界是主 Agent 的 agent 调度审批
                if tool in get_tools_registry().tools_map:
                    get_tools_registry().register_tool(
                        tool,
                        get_tools_registry().tools_map[tool][0],
                        get_tools_registry().tools_map[tool][1],
                        hitl=False,
                        for_agent=agent_name,
                    )

            #然后创建子Agent（惰性导入：本模块经 src/tools/__init__ 自动加载，
            # 顶层导入 agent_runner 会与 agent_runner→tools_registry→toolkits 链形成循环依赖）
            from src.agent_runner import AgentRunner
            sub_agent = AgentRunner.create_runner(
                name=agent_name,
                instructions=self.subagent_meta[agent_name].get("prompt", "You are a helpful assistant.Finish the task user provided"),
                registry=get_tools_registry()
            )

            #最后运行子Agent
            result = sub_agent.run(task)
            payload = {"success": True, "summary": result}
            if sub_agent.hit_turn_limit:
                payload["note"] = "该子 Agent 已达最大轮次，summary 为强制收尾的阶段性总结，任务可能未全部完成"
            return json.dumps(payload, ensure_ascii=False)
        except SubAgentRuntimeException as e:
            logger.error(f"{agent_name}运行时出错：{str(e)}")
            return json.dumps({
                "success": False,
                "error": f"{agent_name}运行时出错：{str(e)}"
            }, ensure_ascii=False)
        except Exception as e:
            logger.error(f"{agent_name}运行时出现未知错误：{str(e)}")
            return json.dumps({
                "success": False,
                "error": f"{agent_name}运行时出现未知错误：{str(e)}"
            }, ensure_ascii=False)


SUB_AGENT_REGISTRY = SubAgentRegistry()

AGENT_SCHEMA = {
    "type": "function",
    "function": {
        "name": "agent",
        "description": get_prompt_loader().load_tool_manual("agent"),
        "parameters": {
            "type": "object",
            "properties": {
                "agent_name": {"type": "string", "description": "子Agent的名称"},
                "task": {"type": "string", "description": "以自然语言描述的任务"},
                "description": {"type": "string", "description": "用自然语言描述本次调用要做什么，会显示在终端"},
                "background": {"type": "boolean", "description": "是否在后台执行；仅主 Agent 可用，子 Agent 永远不允许调用本工具。后台结果在下一轮 AgentLoop 开始时被动注入，默认False"},
            },
            "required": ["agent_name", "task", "description"],
        },
    },
}

get_tools_registry().register_tool("agent", SUB_AGENT_REGISTRY.agent, AGENT_SCHEMA, hitl=True, for_agent="Brain_Agent")

def get_sub_agent_registry():
    return SUB_AGENT_REGISTRY
