"""Yuzhou Agent MCP stdio 客户端与多服务工具注册中心（替代硬编码 tool 字典）。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import os
import subprocess
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

from yuzhou_agent.config import (
    APP_NAME,
    MCP_PROTOCOL_VERSION,
    PROJECT_ROOT,
    VERSION,
    load_mcp_servers,
)


class MCPError(RuntimeError):
    """MCP 协议交互异常。"""


@dataclass
class MCPServerConfig:
    name: str
    command: str
    args: List[str] = field(default_factory=list)
    cwd: str = str(PROJECT_ROOT)
    env: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MCPServerConfig":
        return cls(
            name=str(data["name"]),
            command=str(data["command"]),
            args=[str(a) for a in (data.get("args") or [])],
            cwd=str(data.get("cwd") or PROJECT_ROOT),
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
        )


def mcp_tool_to_openai_schema(tool: Dict[str, Any]) -> Dict[str, Any]:
    """将 MCP Tool 定义（inputSchema）动态转换为 OpenAI/百炼函数调用 schema。"""
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}},
        },
    }


def _extract_tool_text(call_result: Dict[str, Any]) -> str:
    content = call_result.get("content") or []
    parts: List[str] = []
    for block in content:
        if not isinstance(block, dict):
            parts.append(str(block))
            continue
        btype = block.get("type")
        if btype == "text":
            parts.append(str(block.get("text", "")))
        else:
            parts.append(json.dumps(block, ensure_ascii=False))
    return "\n".join(parts) if parts else ""


class MCPStdioClient:
    """基于 JSON-RPC 2.0 stdio 子进程的 MCP 客户端。"""

    def __init__(self, config: MCPServerConfig) -> None:
        self.config = config
        self._proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._stderr_lines: Deque[str] = deque(maxlen=50)
        self._stderr_thread: Optional[threading.Thread] = None
        self.server_info: Dict[str, Any] = {}
        self.capabilities: Dict[str, Any] = {}
        self.protocol_version: str = MCP_PROTOCOL_VERSION
        self.connected: bool = False
        self.last_error: Optional[str] = None

    def _drain_stderr(self, stream) -> None:
        try:
            for line in stream:
                text = line.rstrip()
                if text:
                    self._stderr_lines.append(text)
        except Exception:
            pass

    def _is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def connect(self) -> Dict[str, Any]:
        with self._lock:
            if self.connected and self._is_alive():
                return self.server_info

            self._close_unlocked()
            self._stderr_lines.clear()
            self.last_error = None

            env = os.environ.copy()
            env.update(self.config.env)
            env.setdefault("PYTHONUTF8", "1")
            env.setdefault("PYTHONIOENCODING", "utf-8")

            try:
                popen_kwargs: Dict[str, Any] = {
                    "stdin": subprocess.PIPE,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "text": True,
                    "encoding": "utf-8",
                    "errors": "replace",
                    "bufsize": 1,
                    "cwd": self.config.cwd,
                    "env": env,
                }
                # Windows 下无控制台窗口启动（避免 pythonw.exe 桌面端闪烁黑框）
                if os.name == "nt":
                    popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._proc = subprocess.Popen(
                    [self.config.command, *self.config.args],
                    **popen_kwargs,
                )
            except OSError as e:
                self.last_error = f"无法启动 MCP 服务 {self.config.name}: {e}"
                raise MCPError(self.last_error) from e

            if self._proc.stderr is not None:
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr,
                    args=(self._proc.stderr,),
                    daemon=True,
                )
                self._stderr_thread.start()

            try:
                init_result = self._request_unlocked("initialize", {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {
                        "name": APP_NAME,
                        "version": VERSION,
                    },
                })
                self.protocol_version = str(init_result.get("protocolVersion") or MCP_PROTOCOL_VERSION)
                self.capabilities = init_result.get("capabilities") or {}
                self.server_info = init_result.get("serverInfo") or {"name": self.config.name}
                self._notify_unlocked("notifications/initialized", {})
                self.connected = True
                return init_result
            except Exception as e:
                self.last_error = str(e)
                self._close_unlocked()
                raise

    def _send_raw_unlocked(self, payload: Dict[str, Any]) -> None:
        if not self._is_alive() or self._proc is None or self._proc.stdin is None:
            stderr_tail = " | ".join(self._stderr_lines)
            detail = f" ({stderr_tail})" if stderr_tail else ""
            raise MCPError(f"MCP 服务 {self.config.name} 进程未运行{detail}")
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        self._proc.stdin.write(line)
        self._proc.stdin.flush()

    def _notify_unlocked(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._send_raw_unlocked(payload)

    def _request_unlocked(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params

        self._send_raw_unlocked(payload)
        assert self._proc is not None and self._proc.stdout is not None

        while True:
            raw_line = self._proc.stdout.readline()
            if not raw_line:
                stderr_tail = " | ".join(self._stderr_lines)
                detail = f" ({stderr_tail})" if stderr_tail else ""
                raise MCPError(f"MCP 服务 {self.config.name} 提前关闭连接{detail}")
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as e:
                raise MCPError(f"MCP 服务返回非法 JSON：{e}") from e

            # 跳过异步通知消息
            if "id" not in msg:
                continue
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                err = msg["error"]
                raise MCPError(f"MCP 错误 [{err.get('code')}]: {err.get('message')}")
            result = msg.get("result")
            return result if isinstance(result, dict) else {"value": result}

    def request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            if not self.connected or not self._is_alive():
                self.connect()
            return self._request_unlocked(method, params)

    def ping(self) -> bool:
        try:
            self.request("ping", {})
            return True
        except Exception:
            return False

    def list_tools(self) -> List[Dict[str, Any]]:
        result = self.request("tools/list", {})
        tools = result.get("tools") or []
        return [t for t in tools if isinstance(t, dict) and t.get("name")]

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self.request("tools/call", {
            "name": name,
            "arguments": arguments or {},
        })

    def _close_unlocked(self) -> None:
        self.connected = False
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def __enter__(self) -> "MCPStdioClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class MCPToolHub:
    """统一管理多个 MCP Server，动态完成工具发现、Schema 转换与调用路由。"""

    def __init__(self, server_configs: Optional[List[MCPServerConfig]] = None) -> None:
        raw_cfgs = server_configs
        if raw_cfgs is None:
            raw_cfgs = [MCPServerConfig.from_dict(c) for c in load_mcp_servers()]
        self._configs = raw_cfgs
        self._clients: Dict[str, MCPStdioClient] = {
            cfg.name: MCPStdioClient(cfg) for cfg in self._configs
        }
        self._tool_registry: Dict[str, Tuple[str, Dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._connected_once = False

    def connect_all(self, reload_tools: bool = True) -> Dict[str, Any]:
        with self._lock:
            new_registry: Dict[str, Tuple[str, Dict[str, Any]]] = {}
            for name, client in self._clients.items():
                try:
                    client.connect()
                    if reload_tools:
                        for tool in client.list_tools():
                            tool_name = tool["name"]
                            if tool_name not in new_registry:
                                new_registry[tool_name] = (name, tool)
                except Exception as e:
                    client.last_error = str(e)
            if reload_tools:
                self._tool_registry = new_registry
            self._connected_once = True
            return self.status()

    def ensure_connected(self) -> None:
        if not self._connected_once or not self._tool_registry:
            self.connect_all(reload_tools=True)

    def list_tools(self) -> List[Dict[str, Any]]:
        self.ensure_connected()
        with self._lock:
            items: List[Dict[str, Any]] = []
            for name, (server_name, spec) in self._tool_registry.items():
                items.append({
                    "name": name,
                    "server": server_name,
                    "description": spec.get("description", ""),
                    "inputSchema": spec.get("inputSchema") or {"type": "object", "properties": {}},
                })
            return items

    def get_llm_tools(self) -> List[Dict[str, Any]]:
        """返回从 MCP tools/list 动态转换而来的模型工具定义列表。"""
        self.ensure_connected()
        with self._lock:
            return [mcp_tool_to_openai_schema(spec) for _, spec in self._tool_registry.values()]

    def call_tool(self, func_name: str, raw_args: Any) -> Dict[str, Any]:
        """经由 MCP tools/call 执行工具调用并返回统一执行摘要。"""
        started = time.perf_counter()

        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError as e:
                return {
                    "name": func_name,
                    "server": None,
                    "protocol": "mcp",
                    "args": {"raw": raw_args},
                    "result": f"错误：工具参数不是合法 JSON ({e})",
                    "is_error": True,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            args = {}

        self.ensure_connected()
        with self._lock:
            entry = self._tool_registry.get(func_name)
        if not entry:
            return {
                "name": func_name,
                "server": None,
                "protocol": "mcp",
                "args": args,
                "result": f"错误：MCP 注册表中不存在工具 '{func_name}'",
                "is_error": True,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }

        server_name, _ = entry
        client = self._clients[server_name]
        try:
            call_result = client.call_tool(func_name, args)
            text = _extract_tool_text(call_result)
            is_error = bool(call_result.get("isError", False))
            return {
                "name": func_name,
                "server": server_name,
                "protocol": "mcp",
                "args": args,
                "result": text,
                "is_error": is_error,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }
        except Exception as e:
            return {
                "name": func_name,
                "server": server_name,
                "protocol": "mcp",
                "args": args,
                "result": f"错误：MCP 工具调用失败 ({e})",
                "is_error": True,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }

    def status(self) -> Dict[str, Any]:
        servers: List[Dict[str, Any]] = []
        any_connected = False
        for name, client in self._clients.items():
            alive = client.connected and client._is_alive()
            if alive:
                any_connected = True
            tool_count = sum(1 for srv, _ in self._tool_registry.values() if srv == name)
            servers.append({
                "name": name,
                "transport": "stdio",
                "connected": alive,
                "protocol_version": client.protocol_version,
                "server_info": client.server_info,
                "tool_count": tool_count,
                "error": client.last_error,
            })
        return {
            "protocol": "mcp",
            "protocol_version": MCP_PROTOCOL_VERSION,
            "connected": any_connected,
            "tool_count": len(self._tool_registry),
            "servers": servers,
        }

    def close_all(self) -> None:
        with self._lock:
            for client in self._clients.values():
                client.close()
            self._connected_once = False
