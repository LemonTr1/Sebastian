class SecurityException(Exception):
    pass

class CompactException(Exception):
    pass

class SubAgentRuntimeException(Exception):
    pass

class AgentCancelled(Exception):
    """任务被用户主动中断"""
    pass
