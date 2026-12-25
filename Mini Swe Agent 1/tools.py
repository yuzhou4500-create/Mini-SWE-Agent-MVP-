"""向后兼容转发层：工具协议已升级为 MCP（yuzhou_agent.mcp_server）。"""

from yuzhou_agent.mcp_server import MCP_TOOL_SPECS, YuzhouMCPServer, main

__all__ = ["MCP_TOOL_SPECS", "YuzhouMCPServer", "main"]

if __name__ == "__main__":
    main()
