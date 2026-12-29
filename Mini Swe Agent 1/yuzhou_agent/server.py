"""Yuzhou Agent 前后端分离 HTTP + SSE 服务（纯 Python 标准库）。"""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, unquote, urlparse

from yuzhou_agent.agent import (
    DEFAULT_MAX_STEPS,
    DEFAULT_MODEL_NAME,
    LLMFn,
    SessionManager,
    has_api_key,
)
from yuzhou_agent.config import (
    APP_NAME,
    CHAT_CONTEXT_BUDGET,
    CHAT_MAX_OUTPUT_TOKENS,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_PROVIDER,
    FRONTEND_DIR,
    ICON_PATH,
    SAFE_ROOT,
    VERSION,
    check_ollama_status,
    get_provider_config,
)
from yuzhou_agent.desktop_manager import (
    DesktopManager,
    DesktopPermissionError,
    PlanStateError,
)
from yuzhou_agent.mcp_client import MCPToolHub
from yuzhou_agent.safe_fs import safe_list_entries, safe_read_file
from yuzhou_agent.security import resolve_safe_path
from yuzhou_agent import murmur, model_access

MAX_BODY_BYTES = 2 * 1024 * 1024
SESSION_ITEM_RE = re.compile(r"^/api/sessions/([A-Za-z0-9_-]{1,64})$")
SESSION_CLEAR_RE = re.compile(r"^/api/sessions/([A-Za-z0-9_-]{1,64})/clear$")
SESSION_MEMORY_RE = re.compile(r"^/api/sessions/([A-Za-z0-9_-]{1,64})/memory$")
DESKTOP_PLAN_ITEM_RE = re.compile(r"^/api/desktop/plans/([A-Za-z0-9_-]{1,64})$")
DESKTOP_PLAN_UPDATE_RE = re.compile(r"^/api/desktop/plans/([A-Za-z0-9_-]{1,64})/update$")
DESKTOP_PLAN_CANCEL_RE = re.compile(r"^/api/desktop/plans/([A-Za-z0-9_-]{1,64})/cancel$")
DESKTOP_PLAN_EXEC_RE = re.compile(r"^/api/desktop/plans/([A-Za-z0-9_-]{1,64})/execute/stream$")


class AppState:
    """集中管理服务端会话、MCP 工具中心与桌面管家管理器。"""

    def __init__(
        self,
        *,
        mcp_hub: Optional[MCPToolHub] = None,
        sessions: Optional[SessionManager] = None,
        llm_fn: Optional[LLMFn] = None,
        desktop_manager: Optional[DesktopManager] = None,
        frontend_dir: Path = FRONTEND_DIR,
        memory_path: Optional[Path] = None,
    ) -> None:
        self.mcp_hub = mcp_hub or (sessions.mcp_hub if sessions else MCPToolHub())
        self.sessions = sessions or SessionManager(mcp_hub=self.mcp_hub, memory_path=memory_path)
        self.desktop = desktop_manager or DesktopManager()
        self.llm_fn = llm_fn
        self.frontend_dir = frontend_dir.resolve()
        self.voice = murmur.Dictation()
        self.choices = model_access.ModelChoices(memory_path)

    def close(self) -> None:
        try:
            self.voice.close()
            self.sessions.close()
        finally:
            self.mcp_hub.close_all()


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".js":
        return "application/javascript; charset=utf-8"
    if ext == ".css":
        return "text/css; charset=utf-8"
    if ext == ".html":
        return "text/html; charset=utf-8"
    if ext == ".svg":
        return "image/svg+xml"
    if ext == ".json":
        return "application/json; charset=utf-8"
    guessed, _ = mimetypes.guess_type(str(path))
    if guessed:
        return f"{guessed}; charset=utf-8" if guessed.startswith("text/") else guessed
    return "application/octet-stream"


def make_handler(state: AppState):
    class YuzhouHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            if os.environ.get("QUIET_SERVER") == "1":
                return
            sys.stderr.write(f"[YuzhouAPI] {self.address_string()} - {format % args}\n")

        def _set_cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

        def _allow_session_request(self, path: str) -> bool:
            if not (path.startswith(("/api/sessions", "/api/chat", "/api/memory/"))):
                return True
            origin = self.headers.get("Origin")
            if origin and origin not in (f"http://{self.headers.get('Host')}", f"https://{self.headers.get('Host')}"):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "会话与记忆接口仅接受同源浏览器请求"})
                return False
            return True

        def _send_json(self, status: int, data: Dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._set_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> Dict[str, Any]:
            length_header = self.headers.get("Content-Length", "0").strip()
            try:
                length = int(length_header)
            except ValueError as e:
                raise ValueError("无效的 Content-Length") from e

            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("请求体超出大小限制（最大 2MB）")
            if length == 0:
                return {}

            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise ValueError(f"请求体不是合法 JSON：{e}") from e

            if not isinstance(parsed, dict):
                raise ValueError("JSON 请求体必须是对象")
            return parsed

        def _send_sse_event(self, event: str, data: Dict[str, Any]) -> None:
            payload = json.dumps(data, ensure_ascii=False)
            chunk = f"event: {event}\ndata: {payload}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        def _serve_static(self, raw_path: str) -> None:
            rel = unquote(raw_path).lstrip("/") or "index.html"
            target = (state.frontend_dir / rel).resolve()
            try:
                target.relative_to(state.frontend_dir)
            except ValueError:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "禁止访问静态目录之外的路径"})
                return

            if target.is_dir():
                target = (target / "index.html").resolve()

            if not target.is_file():
                if "." not in Path(rel).name:
                    index_path = state.frontend_dir / "index.html"
                    if index_path.is_file():
                        target = index_path
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到页面资源"})
                        return
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到静态资源"})
                    return

            content = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", _guess_mime(target))
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)

        def _handle_list_files(self, query: Dict[str, list[str]]) -> None:
            rel_path = query.get("path", ["."])[0] or "."
            try:
                resolved = resolve_safe_path(rel_path)
                entries = safe_list_entries(rel_path)
            except PermissionError as e:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
                return
            except FileNotFoundError as e:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e)})
                return
            except (NotADirectoryError, ValueError) as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            current_rel = resolved.relative_to(SAFE_ROOT).as_posix()
            parent_rel = None if resolved == SAFE_ROOT else resolved.parent.relative_to(SAFE_ROOT).as_posix()
            self._send_json(HTTPStatus.OK, {
                "safe_root": str(SAFE_ROOT),
                "path": "." if current_rel == "." else current_rel,
                "parent": parent_rel,
                "entries": entries,
            })

        def _handle_read_file(self, query: Dict[str, list[str]]) -> None:
            rel_path = query.get("path", [""])[0]
            if not rel_path:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "缺少参数 path"})
                return

            try:
                resolved = resolve_safe_path(rel_path)
                content = safe_read_file(rel_path)
            except PermissionError as e:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
                return
            except FileNotFoundError as e:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e)})
                return
            except (IsADirectoryError, ValueError) as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return
            except UnicodeDecodeError:
                self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "仅支持预览 UTF-8 文本文件"})
                return

            self._send_json(HTTPStatus.OK, {
                "path": resolved.relative_to(SAFE_ROOT).as_posix(),
                "full_path": str(resolved),
                "size": resolved.stat().st_size,
                "content": content,
            })

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self._set_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if not self._allow_session_request(path):
                return

            if path == "/favicon.ico":
                if ICON_PATH.is_file():
                    icon_bytes = ICON_PATH.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/x-icon")
                    self.send_header("Content-Length", str(len(icon_bytes)))
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.end_headers()
                    self.wfile.write(icon_bytes)
                else:
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                return

            if path == "/api/providers":
                self._send_json(HTTPStatus.OK, {
                    "default_provider": DEFAULT_PROVIDER,
                    "providers": model_access.public_profiles(),
                    "model_choices": state.choices.read(),
                    "has_cloud_api_key": has_api_key(),
                    "ollama": check_ollama_status(),
                })
                return

            if path == "/api/health":
                ollama = check_ollama_status()
                default_prof = get_provider_config(DEFAULT_PROVIDER)
                self._send_json(HTTPStatus.OK, {
                    "status": "ok",
                    "app_name": APP_NAME,
                    "version": VERSION,
                    "context_engine": "Mini Context v2",
                    "web_search": "DuckDuckGo",
                    "default_provider": DEFAULT_PROVIDER,
                    "providers": model_access.public_profiles(),
                    "model_choices": state.choices.read(),
                    "ollama": ollama,
                    "model": default_prof["model"],
                    "context_budget": default_prof["context_budget"],
                    "chat_context_budget": CHAT_CONTEXT_BUDGET,
                    "chat_max_output_tokens": CHAT_MAX_OUTPUT_TOKENS,
                    "has_api_key": has_api_key(),
                    "safe_root": str(SAFE_ROOT),
                    "max_steps": DEFAULT_MAX_STEPS,
                    "sessions": state.sessions.count(),
                    "mcp": state.mcp_hub.status(),
                    "desktop": state.desktop.status(),
                })
                return

            if path == "/api/desktop/status":
                self._send_json(HTTPStatus.OK, state.desktop.status())
                return

            if path == "/api/desktop/history":
                self._send_json(HTTPStatus.OK, {"history": state.desktop.list_history()})
                return

            d_plan_match = DESKTOP_PLAN_ITEM_RE.match(path)
            if d_plan_match:
                plan = state.desktop.get_plan(d_plan_match.group(1))
                if not plan:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "整理计划不存在"})
                    return
                self._send_json(HTTPStatus.OK, plan)
                return

            if path == "/api/mcp/status":
                self._send_json(HTTPStatus.OK, state.mcp_hub.status())
                return

            if path == "/api/mcp/tools":
                try:
                    tools = state.mcp_hub.list_tools()
                    self._send_json(HTTPStatus.OK, {
                        "protocol": "mcp",
                        "tools": tools,
                        "status": state.mcp_hub.status(),
                    })
                except Exception as e:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)})
                return

            if path == "/api/sessions":
                self._send_json(HTTPStatus.OK, {"sessions": state.sessions.list_sessions()})
                return

            if path == "/api/memory/preferences":
                self._send_json(HTTPStatus.OK, {"preferences": state.sessions.memory.preferences()})
                return

            memory_match = SESSION_MEMORY_RE.match(path)
            if memory_match:
                session = state.sessions.get(memory_match.group(1))
                if session is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "会话不存在"})
                    return
                ref = query.get("ref", [""])[0]
                turn_id = query.get("turn_id", [""])[0]
                if ref or turn_id:
                    try:
                        offset = int(query.get("offset", ["0"])[0])
                        if not 0 <= offset < 2**31:
                            raise ValueError("offset 必须是非负整数")
                        if ref:
                            result = session.memory.read_result(session.session_id, ref, offset, limit=4096)
                        else:
                            role = query.get("role", ["assistant"])[0]
                            result = session.memory.read_turn(session.session_id, turn_id, role, offset, limit=4096)
                    except ValueError:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "检查 offset 和 role 参数"})
                        return
                    if result is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "本会话中找不到该记录"})
                    else:
                        self._send_json(HTTPStatus.OK, result)
                    return
                mode = "chat" if query.get("mode") == ["chat"] else "agent"
                text = query.get("query", [""])[0]
                self._send_json(HTTPStatus.OK, {"matches": session.context.search_memory(mode, text)})
                return

            match = SESSION_ITEM_RE.match(path)
            if match:
                session = state.sessions.get(match.group(1))
                if not session:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "会话不存在"})
                    return
                self._send_json(HTTPStatus.OK, session.to_dict())
                return

            if path == "/api/files":
                self._handle_list_files(query)
                return

            if path == "/api/file":
                self._handle_read_file(query)
                return

            if path.startswith("/api/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未知接口：{path}"})
                return

            self._serve_static(path)

        def reject_post(self, status, reason):
            # Closing with unread bytes can reset the connection on Windows before
            # Edge receives the error. Drain only bounded, unambiguous requests.
            self.close_connection = True
            size = self.headers.get("Content-Length", "")
            if not self.headers.get("Transfer-Encoding") and re.fullmatch("[0-9]{1,5}", size):
                self.connection.settimeout(2)
                try:
                    self.rfile.read(int(size))
                except OSError:
                    pass
            self._send_json(status, {"error": reason})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            key = self.headers.get("X-Yuzhou-Key")
            target = self.headers.get("X-Yuzhou-Provider")
            if key is not None or path == "/api/model-choice":
                if not model_access.local_request(self):
                    return self.reject_post(403, "仅允许本机同源窗口设置模型和密钥。")
            if key is not None:
                if (path not in ("/api/chat", "/api/chat/stream", "/api/desktop/plan")
                        or target not in ("local", "cloud") or not re.fullmatch(r"[!-~]{1,2048}", key)):
                    return self.reject_post(400, "密钥格式或调用目标无效。")
            token = model_access.credential.set((target, key))
            try:
                return self._post()
            finally:
                model_access.credential.reset(token)

        def _post(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._allow_session_request(path):
                return

            if path == "/api/model-choice":
                try:
                    settings = self._read_json_body()
                    choices = state.choices.save(settings.get("provider"), settings.get("model"))
                    return self._send_json(200, {"model_choices": choices})
                except ValueError as exc:
                    return self._send_json(400, {"error": str(exc)})
                except OSError:
                    return self._send_json(500, {"error": "无法写入本地模型设置。"})
            if path == "/api/murmur":
                return murmur.handle(self, state.voice)

            if path == "/api/memory/preferences":
                try:
                    body = self._read_json_body()
                    key, value = body.get("key"), body.get("value")
                    if not isinstance(key, str) or not 1 <= len(key.strip()) <= 80:
                        raise ValueError("偏好名称须为 1 到 80 个字符")
                    if not isinstance(value, str) or len(value) > 500:
                        raise ValueError("偏好值须为最多 500 个字符的文本")
                    state.sessions.memory.set_preference(key.strip(), value.strip())
                    self._send_json(HTTPStatus.OK, {"preferences": state.sessions.memory.preferences()})
                except ValueError as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            if path == "/api/desktop/authorize":
                try:
                    body = self._read_json_body()
                    status_data = state.desktop.set_authorization(
                        authorized=bool(body.get("authorized", False)),
                        mode=str(body.get("mode") or "real"),
                        mock_root=body.get("mock_root"),
                        allow_content_preview=body.get("allow_content_preview"),
                    )
                    self._send_json(HTTPStatus.OK, status_data)
                except (ValueError, FileNotFoundError) as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            if path == "/api/desktop/scan":
                try:
                    body = self._read_json_body()
                    include = body.get("include_snippets")
                    result = state.desktop.scan_desktop(
                        include_snippets=bool(include) if include is not None else None
                    )
                    self._send_json(HTTPStatus.OK, result)
                except DesktopPermissionError as e:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
                except Exception as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            if path == "/api/desktop/plan":
                try:
                    body = self._read_json_body()
                    instruction = str(body.get("instruction") or "帮我整理一下桌面")
                    rules = str(body.get("rules") or "") or None
                    include = body.get("include_snippets")
                    provider = body.get("provider")
                    model = body.get("model")
                    prof = get_provider_config(provider)
                    plan_llm = (lambda msgs: state.llm_fn(msgs, model or prof["model"], [])) if state.llm_fn else None
                    plan = state.desktop.create_plan(
                        instruction,
                        rules=rules,
                        include_snippets=bool(include) if include is not None else None,
                        provider=provider,
                        model=model,
                        llm_fn=plan_llm,
                    )
                    self._send_json(HTTPStatus.CREATED, plan)
                except DesktopPermissionError as e:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
                except Exception as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            d_upd = DESKTOP_PLAN_UPDATE_RE.match(path)
            if d_upd:
                try:
                    body = self._read_json_body()
                    plan = state.desktop.update_plan(d_upd.group(1), body.get("moves") or [])
                    self._send_json(HTTPStatus.OK, plan)
                except KeyError as e:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e)})
                except (PlanStateError, PermissionError, ValueError) as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            d_cancel = DESKTOP_PLAN_CANCEL_RE.match(path)
            if d_cancel:
                try:
                    plan = state.desktop.cancel_plan(d_cancel.group(1))
                    self._send_json(HTTPStatus.OK, plan)
                except KeyError as e:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e)})
                except PlanStateError as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            d_exec = DESKTOP_PLAN_EXEC_RE.match(path)
            if d_exec:
                self._handle_desktop_execute(d_exec.group(1))
                return

            if path == "/api/desktop/undo":
                try:
                    body = self._read_json_body()
                    result = state.desktop.undo_batch(body.get("batch_id"))
                    self._send_json(HTTPStatus.OK, result)
                except DesktopPermissionError as e:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
                except KeyError as e:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e)})
                except Exception as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            if path == "/api/mcp/reload":
                try:
                    status = state.mcp_hub.connect_all(reload_tools=True)
                    self._send_json(HTTPStatus.OK, {
                        "status": status,
                        "tools": state.mcp_hub.list_tools(),
                    })
                except Exception as e:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)})
                return

            if path == "/api/sessions":
                try:
                    body = self._read_json_body()
                except ValueError as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                    return
                provider = body.get("provider") or DEFAULT_PROVIDER
                mode = body.get("mode") or "agent"
                prof = get_provider_config(provider)
                model = body.get("model") or prof["model"]
                max_steps = int(body.get("max_steps") or DEFAULT_MAX_STEPS)
                session = state.sessions.create(model=model, provider=prof["id"], mode=mode, max_steps=max_steps)
                self._send_json(HTTPStatus.CREATED, session.to_dict())
                return

            clear_match = SESSION_CLEAR_RE.match(path)
            if clear_match:
                session = state.sessions.get(clear_match.group(1))
                if not session:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "会话不存在"})
                    return
                session.clear()
                self._send_json(HTTPStatus.OK, session.to_dict())
                return

            if path == "/api/chat":
                self._handle_chat(stream=False)
                return

            if path == "/api/chat/stream":
                self._handle_chat(stream=True)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未知接口：{path}"})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._allow_session_request(parsed.path):
                return
            match = SESSION_ITEM_RE.match(parsed.path)
            if not match:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未知接口：{parsed.path}"})
                return
            sid = match.group(1)
            if not state.sessions.delete(sid):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "会话不存在"})
                return
            self._send_json(HTTPStatus.OK, {
                "deleted": sid,
                "sessions": state.sessions.list_sessions(),
            })

        def _handle_desktop_execute(self, plan_id: str) -> None:
            try:
                body = self._read_json_body()
            except ValueError as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            if not bool(body.get("confirmed", False)):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "未经用户确认，禁止执行桌面整理计划。"})
                return

            self.send_response(HTTPStatus.OK)
            self._set_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True

            disconnected = False

            def emit(event: str, payload: Dict[str, Any]) -> None:
                nonlocal disconnected
                if disconnected:
                    return
                try:
                    self._send_sse_event(event, payload)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    disconnected = True

            try:
                state.desktop.execute_plan(plan_id, confirmed=True, on_progress=emit)
            except Exception as e:
                emit("error", {"error": str(e)})

        def _handle_chat(self, stream: bool) -> None:
            try:
                body = self._read_json_body()
            except ValueError as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return

            message = (body.get("message") or "").strip()
            if not message:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "消息内容不能为空"})
                return

            session_id = body.get("session_id") or "default"
            if not re.match(r"^[A-Za-z0-9_-]{1,64}$", str(session_id)):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "无效的 session_id"})
                return

            provider = body.get("provider")
            mode = body.get("mode")
            model = body.get("model")
            raw_max_steps = body.get("max_steps")
            max_steps: Optional[int] = None
            if raw_max_steps is not None:
                try:
                    max_steps = int(raw_max_steps)
                except (TypeError, ValueError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "max_steps 必须是整数"})
                    return

            session = state.sessions.get_or_create(str(session_id))
            if not stream:
                result = session.run_turn(
                    message,
                    model=model,
                    provider=provider,
                    mode=mode,
                    max_steps=max_steps,
                    llm_fn=state.llm_fn,
                )
                self._send_json(HTTPStatus.OK, result)
                return

            self.send_response(HTTPStatus.OK)
            self._set_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True

            disconnected = False

            def emit(event: str, payload: Dict[str, Any]) -> None:
                nonlocal disconnected
                if disconnected:
                    return
                try:
                    self._send_sse_event(event, payload)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    disconnected = True

            session.run_turn(
                message,
                model=model,
                provider=provider,
                mode=mode,
                max_steps=max_steps,
                on_event=emit,
                llm_fn=state.llm_fn,
            )

    return YuzhouHTTPHandler


class YuzhouHTTPServer(ThreadingHTTPServer):
    """带 AppState 生命周期托管的 HTTP 服务器。"""

    def __init__(self, server_address, handler_class, state: AppState) -> None:
        self.app_state = state
        super().__init__(server_address, handler_class)

    def server_close(self) -> None:
        try:
            self.app_state.close()
        finally:
            super().server_close()


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    llm_fn: Optional[LLMFn] = None,
    mcp_hub: Optional[MCPToolHub] = None,
    eager_mcp_connect: bool = True,
    memory_path: Optional[Path] = None,
) -> YuzhouHTTPServer:
    hub = mcp_hub or MCPToolHub()
    state = AppState(mcp_hub=hub, llm_fn=llm_fn, memory_path=memory_path)
    try:
        if eager_mcp_connect:
            hub.connect_all(reload_tools=True)
        return YuzhouHTTPServer((host, port), make_handler(state), state)
    except Exception:
        state.close()
        raise


def run_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    server = create_server(host=host, port=port, eager_mcp_connect=True)
    actual_host, actual_port = server.server_address[:2]
    mcp_status = server.app_state.mcp_hub.status()
    key_status = "已检测" if has_api_key() else "未设置（请在环境变量中配置 DASHSCOPE_API_KEY）"
    print(f"{APP_NAME} v{VERSION} 服务已启动: http://{actual_host}:{actual_port}")
    print(f"安全工作区: {SAFE_ROOT}")
    print(f"默认模型: {DEFAULT_MODEL_NAME}")
    print(
        f"MCP 状态: {'已连接' if mcp_status['connected'] else '未连接'} "
        f"(协议 {mcp_status['protocol_version']}，工具数 {mcp_status['tool_count']})"
    )
    print(f"DASHSCOPE_API_KEY: {key_status}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} HTTP + SSE + MCP 服务")
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
