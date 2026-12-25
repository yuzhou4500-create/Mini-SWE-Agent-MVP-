"""受沙箱保护的本地文件系统原子操作。"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from yuzhou_agent.security import SAFE_ROOT, resolve_safe_path

MAX_READ_BYTES = 1024 * 1024
MAX_WRITE_BYTES = 1024 * 1024


def safe_list_files(dir_path: str = ".", safe_root: Path | None = None) -> List[str]:
    safe_dir = resolve_safe_path(dir_path, safe_root=safe_root)

    if not safe_dir.exists():
        raise FileNotFoundError("目录不存在")
    if not safe_dir.is_dir():
        raise NotADirectoryError("目标不是目录")

    return sorted(item.name for item in safe_dir.iterdir())


def safe_list_entries(dir_path: str = ".", safe_root: Path | None = None) -> List[Dict]:
    root = (safe_root or SAFE_ROOT).resolve()
    safe_dir = resolve_safe_path(dir_path, safe_root=root)

    if not safe_dir.exists():
        raise FileNotFoundError("目录不存在")
    if not safe_dir.is_dir():
        raise NotADirectoryError("目标不是目录")

    entries: List[Dict] = []
    for item in safe_dir.iterdir():
        is_safe = True
        try:
            resolved = item.resolve(strict=False)
            resolved.relative_to(root)
        except (ValueError, OSError, RuntimeError):
            is_safe = False

        try:
            is_dir = item.is_dir()
            size = 0 if is_dir else item.stat().st_size
        except OSError:
            is_dir = False
            size = 0

        entries.append({
            "name": item.name,
            "path": item.relative_to(root).as_posix(),
            "full_path": str(item),
            "type": "dir" if is_dir else "file",
            "size": size,
            "safe": is_safe,
        })

    entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"].lower()))
    return entries


def safe_read_file(file_path: str, safe_root: Path | None = None) -> str:
    safe_file = resolve_safe_path(file_path, safe_root=safe_root)

    if not safe_file.exists():
        raise FileNotFoundError("文件不存在")
    if not safe_file.is_file():
        raise IsADirectoryError("目标不是文件")
    if safe_file.stat().st_size > MAX_READ_BYTES:
        raise ValueError("文件超过单次读取限制")

    return safe_file.read_text(encoding="utf-8")


def safe_write_file(
    file_path: str,
    content: str,
    overwrite: bool = False,
    safe_root: Path | None = None,
) -> str:
    safe_file = resolve_safe_path(file_path, safe_root=safe_root)

    if not isinstance(content, str):
        raise TypeError("写入内容必须是字符串")

    if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("写入内容超过1MB限制")

    safe_file.parent.mkdir(parents=True, exist_ok=True)
    if safe_file.exists() and not safe_file.is_file():
        raise IsADirectoryError("不能将文件写入目录")

    mode = "w" if overwrite else "x"
    with safe_file.open(mode, encoding="utf-8") as f:
        f.write(content)

    return f"成功写入文件：{safe_file}"


def safe_move_file(
    source_path: str,
    destination_path: str,
    overwrite: bool = False,
    create_parents: bool = False,
    safe_root: Path | None = None,
) -> str:
    source = resolve_safe_path(source_path, safe_root=safe_root)
    destination = resolve_safe_path(destination_path, safe_root=safe_root)

    if not source.exists():
        raise FileNotFoundError("源文件不存在")
    if not source.is_file():
        raise IsADirectoryError("目前只支持移动普通文件")
    if source == destination:
        raise ValueError("源路径和目标路径不能相同")

    if not destination.parent.exists():
        if create_parents:
            destination.parent.mkdir(parents=True, exist_ok=True)
        else:
            raise FileNotFoundError("目标目录不存在")
    if not destination.parent.is_dir():
        raise NotADirectoryError("目标父路径不是目录")

    if destination.exists():
        if not destination.is_file():
            raise IsADirectoryError("目标位置不是普通文件")
        if not overwrite:
            raise FileExistsError("目标文件已存在，禁止覆盖")

    if overwrite:
        source.replace(destination)
    else:
        source.rename(destination)

    return f"文件移动成功：{destination}"
