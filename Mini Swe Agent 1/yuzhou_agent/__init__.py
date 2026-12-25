"""Yuzhou Agent —— 基于 MCP 协议的简化前后端分离本地文件 Agent。"""

from yuzhou_agent.agent import AgentSession, SessionManager, YuzhouAgent
from yuzhou_agent.config import APP_NAME, PACKAGE_NAME, SAFE_ROOT, VERSION
from yuzhou_agent.mcp_client import MCPError, MCPServerConfig, MCPStdioClient, MCPToolHub

__version__ = VERSION

__all__ = [
    "APP_NAME",
    "PACKAGE_NAME",
    "SAFE_ROOT",
    "VERSION",
    "__version__",
    "AgentSession",
    "SessionManager",
    "YuzhouAgent",
    "MCPError",
    "MCPServerConfig",
    "MCPStdioClient",
    "MCPToolHub",
]
