"""Yuzhou Agent 统一命令行入口：python -m yuzhou_agent [serve|desktop|cli|mcp|tools]。"""

from __future__ import annotations

import argparse
import json
import sys

from yuzhou_agent.config import (
    APP_NAME,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    VERSION,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="yuzhou-agent",
        description=f"{APP_NAME} v{VERSION}（MCP 协议 + 前后端分离 + 桌面端）",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="启动 Web 后端与简约 UI 服务（默认）")
    p_serve.add_argument("--host", default=DEFAULT_HOST, help="监听地址")
    p_serve.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口")

    p_desktop = sub.add_parser("desktop", help="以独立桌面窗口模式启动 Yuzhou Agent")
    p_desktop.add_argument("--host", default=DEFAULT_HOST, help="监听地址")
    p_desktop.add_argument("--port", type=int, default=0, help="监听端口（0 表示自动分配）")
    p_desktop.add_argument("--width", type=int, default=DEFAULT_WINDOW_WIDTH, help="窗口宽度")
    p_desktop.add_argument("--height", type=int, default=DEFAULT_WINDOW_HEIGHT, help="窗口高度")
    p_desktop.add_argument("--no-browser", action="store_true", help="仅自检启动而不弹出窗口")

    sub.add_parser("cli", help="启动终端交互模式（基于 MCP 工具协议）")
    sub.add_parser("mcp", help="以标准 MCP stdio 服务端模式运行")
    sub.add_parser("tools", help="通过 MCP 客户端连接并打印已发现的工具清单")

    args = parser.parse_args()
    cmd = args.command or "serve"

    if cmd == "serve":
        from yuzhou_agent.server import run_server

        run_server(host=getattr(args, "host", DEFAULT_HOST), port=getattr(args, "port", DEFAULT_PORT))
        return

    if cmd == "desktop":
        from yuzhou_agent.desktop import run_desktop

        rc = run_desktop(
            host=getattr(args, "host", DEFAULT_HOST),
            port=getattr(args, "port", 0),
            width=getattr(args, "width", DEFAULT_WINDOW_WIDTH),
            height=getattr(args, "height", DEFAULT_WINDOW_HEIGHT),
            no_browser=bool(getattr(args, "no_browser", False)),
        )
        sys.exit(rc)

    if cmd == "cli":
        from yuzhou_agent.agent import chat_loop

        chat_loop()
        return

    if cmd == "mcp":
        from yuzhou_agent.mcp_server import main as mcp_main

        mcp_main()
        return

    if cmd == "tools":
        from yuzhou_agent.mcp_client import MCPToolHub

        hub = MCPToolHub()
        try:
            hub.connect_all(reload_tools=True)
            print(json.dumps({
                "status": hub.status(),
                "tools": hub.list_tools(),
            }, ensure_ascii=False, indent=2))
        finally:
            hub.close_all()
        return

    parser.print_help()
    sys.exit(1)


if __name__ == "__main__":
    main()
