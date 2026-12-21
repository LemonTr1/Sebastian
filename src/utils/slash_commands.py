"""REPL 斜杠命令清单与补全判定（纯逻辑，便于测试）。"""

SLASH_COMMANDS = {
    "/quit": "退出",
    "/exit": "退出",
    "/compact": "手动压缩上下文",
    "/model": "设置思考强度（关闭/中等/最高）",
    "/plan": "进入只读规划模式",
    "/approvals": "进入审批执行模式",
    "/yolo": "进入 YOLO 免审批模式",
}


def match_commands(text: str) -> list[str]:
    """返回 text 的全部前缀匹配命令；非斜杠输入返回空。"""
    if not text.startswith("/"):
        return []
    lowered = text.rstrip().lower()
    return [cmd for cmd in SLASH_COMMANDS if cmd.startswith(lowered)]
