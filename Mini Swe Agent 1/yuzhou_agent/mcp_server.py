"""Yuzhou Agent 内置 MCP（Model Context Protocol）stdio 工具服务端。

遵循 JSON-RPC 2.0 换行分隔消息格式（stdout 仅输出协议报文，日志写入 stderr）。
支持方法：initialize、notifications/initialized、ping、tools/list、tools/call。
可独立运行：python -m yuzhou_agent.mcp_server
"""

from __future__ import annotations

import json
import sys
from typing import Any, Callable, Dict, List, Optional, TextIO

from yuzhou_agent.config import MCP_PROTOCOL_VERSION, SAFE_ROOT, VERSION
from yuzhou_agent.desktop_manager import DesktopManager
from yuzhou_agent.safe_fs import (
    safe_list_entries,
    safe_move_file,
    safe_read_file,
    safe_write_file,
)

SERVER_NAME = "yuzhou-fs"
JSONRPC_VERSION = "2.0"

# MCP 标准 Tool 定义（使用 inputSchema 而非 OpenAI function dict）
MCP_TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "list_files",
        "description": f"查看指定文件夹下有哪些文件和子目录（仅限安全工作区 {SAFE_ROOT} 内）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dir_path": {
                    "type": "string",
                    "description": "文件夹路径（相对工作区路径或完整路径，如 '.'）",
                }
            },
            "required": ["dir_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": "读取指定文本文件的全部内容（UTF-8，单文件上限 1MB）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "要读取的文件路径",
                }
            },
            "required": ["file_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_file",
        "description": "向指定路径写入文本内容（若文件或父目录不存在会自动创建，若已存在则覆盖原内容）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "目标文件路径",
                },
                "content": {
                    "type": "string",
                    "description": "要写入的完整文本内容",
                },
            },
            "required": ["file_path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "move_file",
        "description": "移动文件到新路径或重命名文件（目标父目录不存在会自动创建，若目标已存在则拒绝覆盖）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "src_path": {
                    "type": "string",
                    "description": "源文件完整路径或相对工作区路径",
                },
                "dst_path": {
                    "type": "string",
                    "description": "目标文件完整路径或相对工作区路径",
                },
            },
            "required": ["src_path", "dst_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_status",
        "description": "查看 Windows 桌面管家的授权状态、实际桌面路径（兼容 OneDrive/中文路径）与历史记录数",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_scan",
        "description": "扫描已授权桌面目录下的文件元数据（默认跳过系统/隐藏文件与快捷方式，保护项目目录）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_snippets": {
                    "type": "boolean",
                    "description": "是否读取受支持文件的少量摘录（仍需用户授权内容预览开关）",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_plan",
        "description": "根据用户指令生成待确认的桌面整理计划（不会执行任何文件移动，需用户确认后由后端执行）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "instruction": {
                    "type": "string",
                    "description": "用户的整理指令，例如：帮我整理一下桌面 / 只整理 PDF 文件",
                },
                "rules": {
                    "type": "string",
                    "description": "可选的自定义分类规则",
                },
            },
            "required": ["instruction"],
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_history",
        "description": "查询桌面整理的持久化操作日志批次",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_undo",
        "description": "安全撤销上一次（或指定批次的）桌面整理操作（不覆盖原位置已有文件）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "batch_id": {
                    "type": "string",
                    "description": "可选批次编号，省略则撤销最近一次可撤销批次",
                }
            },
            "additionalProperties": False,
        },
    },
]


def _tool_list_files(args: Dict[str, Any]) -> str:
    dir_path = args.get("dir_path", ".")
    if not isinstance(dir_path, str):
        raise ValueError("dir_path 必须是字符串")
    entries = safe_list_entries(dir_path)
    if not entries:
        return "文件夹为空"
    lines: List[str] = []
    for item in entries:
        if not item["safe"]:
            lines.append(f"[受限链接] {item['name']} (位于安全工作区之外，禁止访问)")
        elif item["type"] == "dir":
            lines.append(f"[目录] {item['name']} ({item['full_path']})")
        else:
            lines.append(f"[文件] {item['name']} ({item['full_path']})")
    return "\n".join(lines)


def _tool_read_file(args: Dict[str, Any]) -> str:
    file_path = args.get("file_path")
    if not isinstance(file_path, str):
        raise ValueError("file_path 必须是字符串")
    return safe_read_file(file_path)


def _tool_write_file(args: Dict[str, Any]) -> str:
    file_path = args.get("file_path")
    content = args.get("content")
    if not isinstance(file_path, str):
        raise ValueError("file_path 必须是字符串")
    if not isinstance(content, str):
        raise ValueError("content 必须是字符串")
    return safe_write_file(file_path, content, overwrite=True)


def _tool_move_file(args: Dict[str, Any]) -> str:
    src_path = args.get("src_path")
    dst_path = args.get("dst_path")
    if not isinstance(src_path, str) or not isinstance(dst_path, str):
        raise ValueError("src_path 和 dst_path 必须是字符串")
    return safe_move_file(src_path, dst_path, overwrite=False, create_parents=True)


def _tool_desktop_status(args: Dict[str, Any]) -> str:
    return json.dumps(DesktopManager().status(), ensure_ascii=False, indent=2)


def _tool_desktop_scan(args: Dict[str, Any]) -> str:
    include = args.get("include_snippets")
    result = DesktopManager().scan_desktop(
        include_snippets=bool(include) if include is not None else None
    )
    return json.dumps(result, ensure_ascii=False, indent=2)


def _tool_desktop_plan(args: Dict[str, Any]) -> str:
    instruction = str(args.get("instruction") or "帮我整理一下桌面")
    rules = str(args.get("rules") or "") or None
    plan = DesktopManager().create_plan(instruction, rules=rules)
    return json.dumps(plan, ensure_ascii=False, indent=2)


def _tool_desktop_history(args: Dict[str, Any]) -> str:
    return json.dumps({"history": DesktopManager().list_history()}, ensure_ascii=False, indent=2)


def _tool_desktop_undo(args: Dict[str, Any]) -> str:
    batch_id = args.get("batch_id")
    result = DesktopManager().undo_batch(str(batch_id) if batch_id else None)
    return json.dumps(result, ensure_ascii=False, indent=2)


_HANDLERS: Dict[str, Callable[[Dict[str, Any]], str]] = {
    "list_files": _tool_list_files,
    "read_file": _tool_read_file,
    "write_file": _tool_write_file,
    "move_file": _tool_move_file,
    "desktop_status": _tool_desktop_status,
    "desktop_scan": _tool_desktop_scan,
    "desktop_plan": _tool_desktop_plan,
    "desktop_history": _tool_desktop_history,
    "desktop_undo": _tool_desktop_undo,
}


class YuzhouMCPServer:
    """处理单条 MCP JSON-RPC 2.0 请求的纯协议分发器。"""

    def __init__(self, name: str = SERVER_NAME, version: str = VERSION) -> None:
        self.name = name
        self.version = version
        self.initialized = False

    def _ok(self, req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "result": result}

    def _error(self, req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {
            "jsonrpc": JSONRPC_VERSION,
            "id": req_id,
            "error": {"code": code, "message": message},
        }

    def handle_message(self, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")

        method = message.get("method")
        has_id = "id" in message
        req_id = message.get("id")
        params = message.get("params") or {}

        if not isinstance(method, str):
            return self._error(req_id if has_id else None, -32600, "Missing method")

        # Notification（无 id）不返回响应
        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion")
            negotiated = client_version if isinstance(client_version, str) and client_version else MCP_PROTOCOL_VERSION
            # 约定兼容主流 MCP 协议版本
            if negotiated not in ("2024-11-05", "2025-03-26"):
                negotiated = MCP_PROTOCOL_VERSION
            return self._ok(req_id, {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {
                        "listChanged": False,
                    }
                },
                "serverInfo": {
                    "name": self.name,
                    "version": self.version,
                },
                "instructions": f"Yuzhou Agent 安全文件 MCP 服务，受限工作区：{SAFE_ROOT}",
            })

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            return self._ok(req_id, {"tools": MCP_TOOL_SPECS})

        if method == "tools/call":
            if not isinstance(params, dict):
                return self._error(req_id, -32602, "params must be an object")
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(tool_name, str) or tool_name not in _HANDLERS:
                return self._error(req_id, -32602, f"Unknown tool: {tool_name}")
            if not isinstance(arguments, dict):
                return self._error(req_id, -32602, "arguments must be an object")

            try:
                output = _HANDLERS[tool_name](arguments)
                return self._ok(req_id, {
                    "content": [{"type": "text", "text": str(output)}],
                    "isError": False,
                })
            except Exception as e:
                return self._ok(req_id, {
                    "content": [{"type": "text", "text": f"错误：{e}"}],
                    "isError": True,
                })

        return self._error(req_id, -32601, f"Method not found: {method}")

    def serve_stdio(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> None:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout

        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as e:
                resp = self._error(None, -32700, f"Parse error: {e}")
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()
                continue

            resp = self.handle_message(message)
            if resp is not None:
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()


def main() -> None:
    # 确保 Windows 下 stdio 始终使用 UTF-8
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    server = YuzhouMCPServer()
    server.serve_stdio()


if __name__ == "__main__":
    main()
