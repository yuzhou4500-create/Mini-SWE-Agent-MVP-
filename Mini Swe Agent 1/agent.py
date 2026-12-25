"""向后兼容转发层：实际实现已封装至 yuzhou_agent.agent（基于 MCP 协议）。"""

from yuzhou_agent.agent import (
    AgentSession,
    SessionManager,
    YuzhouAgent,
    ask_llm,
    chat_loop,
    has_api_key,
)

__all__ = [
    "AgentSession",
    "SessionManager",
    "YuzhouAgent",
    "ask_llm",
    "chat_loop",
    "has_api_key",
]

if __name__ == "__main__":
    chat_loop()
