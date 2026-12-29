"""Model preferences are local. Credentials exist only in the current HTTP context."""
from contextvars import ContextVar
from pathlib import Path
import json
import os
import re
import threading
from urllib.parse import urlsplit

from .config import get_provider_profiles
from .desktop_manager import get_desktop_data_dir

credential = ContextVar("model_key", default=(None, None))
lock = threading.Lock()


def inline_key(provider):
    target, key = credential.get()
    return key if provider == target else None


def local_request(handler):
    host = handler.headers.get("Host")
    port = handler.server.server_port
    return (handler.client_address[0] == "127.0.0.1" and
            host in (f"127.0.0.1:{port}", f"localhost:{port}") and
            handler.headers.get("Origin") == f"http://{host}")


def public_profiles():
    # Never expose a configured local token, URL credentials or query strings.
    profiles = []
    for p in get_provider_profiles().values():
        info = {k: p[k] for k in ("id", "label", "model", "context_budget", "requires_env_key")}
        info["host"] = urlsplit(p["chat_url"]).hostname
        profiles.append(info)
    return profiles


def valid_model(name):
    return (isinstance(name, str) and 0 < len(name) <= 160 and
            not re.search(r"[\s\x00-\x1f\x7f]", name) and not name.lower().startswith("sk-"))


class ModelChoices:
    def __init__(self, memory_path=None):
        base = Path(memory_path).parent if memory_path else get_desktop_data_dir()
        self.path = base / "model_choices.json"

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {k: v for k, v in data.items() if k in ("local", "cloud") and valid_model(v)}
        except (OSError, ValueError):
            pass
        return {}

    def save(self, provider, name):
        if provider not in ("local", "cloud") or not valid_model(name):
            raise ValueError("请输入正确的模型 ID，不含空格或密钥。")
        with lock:
            choices = self.read()
            choices[provider] = name
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(choices, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        return choices
