import json
from pathlib import Path
import typer
import re
from typing import List, Optional, NamedTuple
from src.logs.app_log import get_log
from src.tools.tools_registry import get_tools_registry
from src.utils.load_prompt import get_prompt_loader
from src.utils.exceptions import SubAgentRuntimeException
from src.utils.background_task_manager import get_background_task_manager
from src.utils.agent_context import is_subagent_context

BACKGROUND_TASK_MANAGER = get_background_task_manager()
logger = get_log()

#自定义子代理，如果此路径存在且非空优先从该路径提取
PRIVILEGE_DIR = Path.home() / ".sebastian" / ".agents"

#如果上述路径不存在则使用默认子代理
DEFAULT_DIR = Path(__file__).parent.parent.parent / "agents" / "subagents"

class SubAgentConfig(NamedTuple):
    name: Optional[str]
    description: Optional[str]
    tools: List[str]
    body: str

class SubAgentRegistry:
    def __init__(self):
        self.subagent_dir = PRIVILEGE_DIR
        self.subagent_meta: dict[str, dict] = {}
        self._load_all()

    def _parse_frontmatter(self, file_name: str, content: str) -> SubAgentConfig:
        """
        解析 subagent.md 文件，提取 YAML frontmatter 和提示词正文。

        Args:
            content: 文件完整文本内容

        Returns:
            SubAgentConfig: name, description, tools, body
        """
        content = content.lstrip("\ufeff")

        pattern = r"^---\s*\n(.*?)\n---\s*\n(.*)$"
        match = re.match(pattern, content, re.DOTALL)
        if not match:
            import warnings
            warnings.warn(f"{file_name}.md 文件缺少 YAML frontmatter或格式不正确，加载SubAgent信息失败。")
            logger.error(f"{file_name}.md 文件缺少 YAML frontmatter或格式不正确，加载SubAgent信息失败。")
            return SubAgentConfig(name=None, description=None, tools=[], body=content)

        frontmatter_text, body = match.group(1), match.group(2).strip()
        name: Optional[str] = None
        description: Optional[str] = None
        tools: List[str] = []

        # 逐行解析 frontmatter（只支持 key: value 单层结构）
        for line in frontmatter_text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue  # 跳过空行和注释

            if ":" not in line:
                continue  # 跳过不符合 key: value 的行

            key, value = line.split(":", 1)
            key = key.strip()
            value = value.strip()

            if key == "name":
                name = value
            elif key == "description":
                description = value
            elif key == "tools":
                # 核心：用正则 \s*,\s* 分割，允许任意数量空白（包括0个）
                if value:
                    tools = [t.strip() for t in re.split(r"\s*,\s*", value) if t.strip()]

        return SubAgentConfig(name, description, tools, body)


    def _load_all(self):
        """
            从md文件中提取出子代理的元信息
            self.subagent_meta = {
                "subagent_name1": {
                    "description": str, "子代理描述",
                    "tools": list, 子代理可用工具集合,
                    "body": str, "子代理的system prompt"
                },
                "subagent_name2": {
                    ...
                }
            }
        """
        if not self.subagent_dir.is_dir():
            self.subagent_dir.mkdir(parents=True, exist_ok=True)

        if not list(self.subagent_dir.glob("*.md")):
            self.subagent_dir = DEFAULT_DIR

        for path in self.subagent_dir.glob("*.md"):
            with path.open("r", encoding="utf-8") as f:
                content = f.read()
                meta = self._parse_frontmatter(f.name, content)
                if meta.name is not None and meta.description is not None:
                    self.subagent_meta[meta.name] = {
                        "description": meta.description,
                        "tools": meta.tools,
                        "body": meta.body,
                    }

        if self.subagent_meta == {} and self.subagent_dir == PRIVILEGE_DIR:
            typer.echo(typer.style(f"\n> [Warn]检测到{str(PRIVILEGE_DIR)}中无有效SubAgent信息，已切换至默认",fg=typer.colors.YELLOW))
            logger.warning(f"检测到{str(PRIVILEGE_DIR)}中无有效SubAgent信息，已切换至默认")
            self.subagent_dir = DEFAULT_DIR

            for path in self.subagent_dir.glob("*.md"):
                with path.open("r", encoding="utf-8") as f:
                    content = f.read()
                    meta = self._parse_frontmatter(f.name, content)
                    if meta.name is not None and meta.description is not None:
                        self.subagent_meta[meta.name] = {
                            "description": meta.description,
                            "tools": meta.tools,
                            "body": meta.body,
                        }

    def describe_available(self) -> str:
        if not self.subagent_meta:
            return "(no subagents available)"
        lines = []
        for name in sorted(self.subagent_meta):
            description = self.subagent_meta[name].get("description", "No description provided.")
            tools = self.subagent_meta[name].get("tools", [])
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
                #绝不允许子Agent可以嵌套调用子Agent
                if tool == "agent": continue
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
                instructions=self.subagent_meta[agent_name].get("body", "You are a helpful assistant.Finish the task user provided"),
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



