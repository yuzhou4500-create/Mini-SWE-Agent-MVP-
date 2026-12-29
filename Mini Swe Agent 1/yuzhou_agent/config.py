"""Yuzhou Agent 全局配置与 MCP 服务配置加载。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List

APP_NAME = "Yuzhou Agent"
PACKAGE_NAME = "yuzhou-agent"
VERSION = "0.4.0"

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent
FRONTEND_DIR = PACKAGE_ROOT / "frontend"
ASSETS_DIR = PACKAGE_ROOT / "assets"
ICON_PATH = ASSETS_DIR / "yuzhou_agent.ico"

DESKTOP_DATA_DIR = Path(
    os.environ.get("LOCALAPPDATA") or Path.home() / ".yuzhou_agent"
) / "YuzhouAgent"
DEFAULT_WINDOW_WIDTH = 1240
DEFAULT_WINDOW_HEIGHT = 820

SAFE_ROOT = Path(os.environ.get("YUZHOU_SAFE_ROOT", r"D:\FileOrganizerTest")).resolve()

DEFAULT_BASE_URL = os.environ.get(
    "DASHSCOPE_BASE_URL",
    "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
)
DEFAULT_MODEL_NAME = os.environ.get("DASHSCOPE_MODEL", "qwen4-max")

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
OLLAMA_MODEL_NAME = os.environ.get("OLLAMA_MODEL", "yuzhou-qwen35:4b-zh-v4")
OLLAMA_API_KEY = os.environ.get("OLLAMA_API_KEY", "ollama")
OLLAMA_CONTEXT_BUDGET = int(os.environ.get("OLLAMA_CONTEXT_BUDGET", "8192"))
CLOUD_CONTEXT_BUDGET = int(os.environ.get("CLOUD_CONTEXT_BUDGET", "32768"))

CHAT_CONTEXT_BUDGET = 2048
CHAT_MAX_OUTPUT_TOKENS = 384

DEFAULT_PROVIDER = os.environ.get("YUZHOU_DEFAULT_PROVIDER", "local")
DEFAULT_MAX_STEPS = 10
DEFAULT_HOST = os.environ.get("HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("PORT", "8000"))

MCP_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_MCP_CONFIG_PATH = PROJECT_ROOT / "mcp_config.json"


def normalize_chat_completions_url(base_url: str) -> str:
    """将 OpenAI 兼容 Base URL 规范化为 /chat/completions 端点。"""
    cleaned = (base_url or "").strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


def get_provider_profiles() -> Dict[str, Dict[str, Any]]:
    """返回本地 Ollama 与云端百炼两套模型配置（不暴露真实云端 Key）。"""
    return {
        "local": {
            "id": "local",
            "label": "本地 Ollama",
            "base_url": OLLAMA_BASE_URL,
            "chat_url": normalize_chat_completions_url(OLLAMA_BASE_URL),
            "model": OLLAMA_MODEL_NAME,
            "api_key_placeholder": OLLAMA_API_KEY,
            "context_budget": OLLAMA_CONTEXT_BUDGET,
            "requires_env_key": False,
            "timeout": 120,
        },
        "cloud": {
            "id": "cloud",
            "label": "云端 API",
            "base_url": DEFAULT_BASE_URL,
            "chat_url": normalize_chat_completions_url(DEFAULT_BASE_URL),
            "model": DEFAULT_MODEL_NAME,
            "api_key_placeholder": "",
            "context_budget": CLOUD_CONTEXT_BUDGET,
            "requires_env_key": True,
            "timeout": 45,
        },
    }


def get_provider_config(provider: str | None = None) -> Dict[str, Any]:
    profiles = get_provider_profiles()
    pid = (provider or DEFAULT_PROVIDER).strip().lower()
    if pid not in profiles:
        pid = "cloud" if pid in ("dashscope", "aliyun") else "local"
    return profiles[pid]


def check_ollama_status(base_url: str | None = None, timeout: float = 1.2) -> Dict[str, Any]:
    """轻量探测本地 Ollama /v1/models 可用性与已加载模型列表。"""
    import urllib.request

    root = (base_url or OLLAMA_BASE_URL).strip().rstrip("/")
    if root.endswith("/chat/completions"):
        root = root[: -len("/chat/completions")]
    models_url = f"{root}/models"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(models_url, timeout=timeout) as res:
            data = json.loads(res.read().decode("utf-8"))
            ids = [str(m.get("id")) for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
            return {"online": True, "models": ids, "base_url": root}
    except Exception as e:
        return {"online": False, "models": [], "base_url": root, "error": str(e)}


def get_default_mcp_servers() -> List[Dict[str, Any]]:
    """返回内置的 yuzhou-fs MCP stdio 服务配置。"""
    return [
        {
            "name": "yuzhou-fs",
            "command": sys.executable,
            "args": ["-u", "-m", "yuzhou_agent.mcp_server"],
            "cwd": str(PROJECT_ROOT),
            "env": {
                "YUZHOU_SAFE_ROOT": str(SAFE_ROOT),
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
            },
        }
    ]


def load_mcp_servers(config_path: Path | str | None = None) -> List[Dict[str, Any]]:
    """优先读取 mcp_config.json（标准 mcpServers 结构），否则使用内置 yuzhou-fs 服务。"""
    raw_path = config_path or os.environ.get("YUZHOU_MCP_CONFIG")
    path = Path(raw_path) if raw_path else DEFAULT_MCP_CONFIG_PATH

    if not path.is_file():
        return get_default_mcp_servers()

    data = json.loads(path.read_text(encoding="utf-8"))
    servers_map = data.get("mcpServers") or {}
    if not isinstance(servers_map, dict) or not servers_map:
        return get_default_mcp_servers()

    configs: List[Dict[str, Any]] = []
    for name, cfg in servers_map.items():
        if not isinstance(cfg, dict) or not cfg.get("command"):
            continue
        configs.append({
            "name": str(name),
            "command": str(cfg["command"]),
            "args": [str(a) for a in (cfg.get("args") or [])],
            "cwd": str(cfg.get("cwd") or PROJECT_ROOT),
            "env": {str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
        })
    return configs or get_default_mcp_servers()
