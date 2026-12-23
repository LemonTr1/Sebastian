"""当前执行工具的 Agent 身份。

工具函数本身拿不到 AgentRunner 的 name，但后台执行权限需要按调用方区分：
主 Agent 可以启动后台任务，子 Agent 永远只能同步执行。这里用 ContextVar
在工具调用期间传递身份，调用结束后立即恢复。
"""
import contextvars

MAIN_AGENT_NAME = "Brain_Agent"

CURRENT_AGENT = contextvars.ContextVar("sebastian_current_agent", default=MAIN_AGENT_NAME)


def current_agent_name() -> str:
    return CURRENT_AGENT.get()


def is_subagent_context() -> bool:
    return CURRENT_AGENT.get() != MAIN_AGENT_NAME
