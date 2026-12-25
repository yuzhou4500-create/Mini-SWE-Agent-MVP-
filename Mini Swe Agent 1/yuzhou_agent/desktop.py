"""Yuzhou Agent 桌面端启动器（独立无边框浏览器应用窗口 + 自动生命周期管理）。

优先使用系统内置 Microsoft Edge / Chrome 的 `--app=` 独立桌面窗口模式：
- 无地址栏、无标签页、独立窗口与任务栏图标
- 隔离的 WebView 用户目录（关闭窗口后自动回收后端服务与 MCP 子进程）
- pythonw.exe 无黑框运行，日志自动写入 %LOCALAPPDATA%\\YuzhouAgent\\desktop.log
- 若系统未检测到 Edge/Chrome，自动回退为系统默认浏览器 + tkinter 控制窗
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable, List, Optional
import urllib.error
import urllib.request
import webbrowser

from yuzhou_agent.config import (
    APP_NAME,
    DEFAULT_HOST,
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    DESKTOP_DATA_DIR,
    VERSION,
)
from yuzhou_agent.server import create_server


def _ensure_stdio_streams(log_dir: Path) -> None:
    """pythonw.exe 下 sys.stdout/sys.stderr 为 None，重定向至日志文件避免写入报错。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = (log_dir / "desktop.log").open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = log_file  # type: ignore[assignment]


def find_app_browser() -> Optional[Path]:
    """按优先级查找支持 `--app=` 独立桌面窗口的 Chromium 浏览器。"""
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_app = os.environ.get("LOCALAPPDATA", "")

    candidates: List[Path] = [
        Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    if local_app:
        candidates.append(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe")

    for exe in candidates:
        if exe.is_file():
            return exe

    for name in ("msedge", "chrome", "chromium", "google-chrome"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def wait_for_health(url: str, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    health_url = f"{url.rstrip('/')}/api/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as res:
                if res.status == 200:
                    data = json.loads(res.read().decode("utf-8"))
                    if data.get("status") == "ok":
                        return True
        except Exception:
            time.sleep(0.1)
    return False


def _read_running_url(state_file: Path) -> Optional[str]:
    if not state_file.is_file():
        return None
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        url = str(data.get("url") or "").strip()
        if url and wait_for_health(url, timeout=0.8):
            return url
    except Exception:
        pass
    return None


def _write_state(state_file: Path, url: str) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(
        json.dumps({"url": url, "pid": os.getpid(), "version": VERSION}, ensure_ascii=False),
        encoding="utf-8",
    )


def _remove_state(state_file: Path) -> None:
    try:
        if state_file.is_file():
            state_file.unlink()
    except OSError:
        pass


def _build_browser_args(browser_exe: Path, url: str, profile_dir: Path, width: int, height: int) -> List[str]:
    return [
        str(browser_exe),
        f"--app={url}",
        f"--window-size={width},{height}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--disable-extensions",
        "--disable-features=Translate,msEdgeSidebarV2",
    ]


def _run_tk_fallback(url: str) -> None:
    """无 Edge/Chrome 时的极简回退控制窗。"""
    webbrowser.open(url)
    try:
        import tkinter as tk

        root = tk.Tk()
        root.title(f"{APP_NAME} v{VERSION}")
        root.geometry("360x150")
        root.resizable(False, False)
        root.configure(bg="#FAF9F7")

        tk.Label(
            root,
            text=APP_NAME,
            font=("Microsoft YaHei UI", 14, "bold"),
            bg="#FAF9F7",
            fg="#1C1B18",
        ).pack(pady=(22, 6))
        tk.Label(
            root,
            text=f"服务运行中：{url}",
            font=("Consolas", 10),
            bg="#FAF9F7",
            fg="#68645C",
        ).pack(pady=(0, 14))
        tk.Button(
            root,
            text="退出并关闭服务",
            command=root.destroy,
            bg="#1C1B18",
            fg="#FFFFFF",
            relief="flat",
            padx=18,
            pady=6,
        ).pack()
        root.mainloop()
    except Exception:
        try:
            input("按回车键退出 Yuzhou Agent...")
        except EOFError:
            pass


def run_desktop(
    *,
    host: str = DEFAULT_HOST,
    port: int = 0,
    width: int = DEFAULT_WINDOW_WIDTH,
    height: int = DEFAULT_WINDOW_HEIGHT,
    data_dir: Optional[Path] = None,
    no_browser: bool = False,
    browser_launcher: Optional[Callable[[str, Path], int]] = None,
) -> int:
    """启动本地后端（含 MCP 子进程）与独立桌面窗口，关闭窗口后自动退出。"""
    app_data = (data_dir or DESKTOP_DATA_DIR).resolve()
    app_data.mkdir(parents=True, exist_ok=True)
    _ensure_stdio_streams(app_data)

    state_file = app_data / "runtime.json"
    profile_dir = app_data / "webview_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    # 若已有桌面实例在运行，直接复用其后端打开窗口
    existing_url = _read_running_url(state_file)
    if existing_url and not no_browser and browser_launcher is None:
        browser_exe = find_app_browser()
        if browser_exe:
            args = _build_browser_args(browser_exe, existing_url, profile_dir, width, height)
            subprocess.Popen(args)
        else:
            webbrowser.open(existing_url)
        return 0

    memory_path = None
    if data_dir is not None:
        memory_path = app_data / "context.sqlite3"
    server = create_server(host=host, port=port, eager_mcp_connect=True, memory_path=memory_path)
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    _write_state(state_file, url)

    try:
        if not wait_for_health(url, timeout=10.0):
            raise RuntimeError(f"{APP_NAME} 本地后端启动超时：{url}")

        print(f"[{APP_NAME}] 桌面端后端已就绪：{url}")

        if no_browser:
            return 0

        if browser_launcher is not None:
            return int(browser_launcher(url, profile_dir))

        browser_exe = find_app_browser()
        if browser_exe is not None:
            cmd = _build_browser_args(browser_exe, url, profile_dir, width, height)
            proc = subprocess.Popen(cmd)
            return int(proc.wait())

        _run_tk_fallback(url)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        _remove_state(state_file)
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
        print(f"[{APP_NAME}] 桌面端已安全退出。")
