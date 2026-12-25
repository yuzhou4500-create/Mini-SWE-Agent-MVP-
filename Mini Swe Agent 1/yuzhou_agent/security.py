"""工作区路径安全沙箱校验。"""

from __future__ import annotations

from pathlib import Path

from yuzhou_agent.config import SAFE_ROOT


def resolve_safe_path(target_path: str, safe_root: Path | None = None) -> Path:
    root = (safe_root or SAFE_ROOT).resolve()

    if not isinstance(target_path, str) or not target_path:
        raise ValueError("路径不能为空")

    if "\x00" in target_path:
        raise ValueError("路径包含非法字符")

    raw_path = Path(target_path)

    if ".." in raw_path.parts:
        raise PermissionError("禁止使用 .. 进行路径跳转")

    if not raw_path.is_absolute():
        if raw_path.drive or raw_path.root:
            raise PermissionError("不允许使用不完整的绝对路径")
        candidate = root / raw_path
    else:
        candidate = raw_path

    try:
        resolved = candidate.resolve(strict=False)
        resolved.relative_to(root)
    except ValueError as e:
        raise PermissionError("禁止访问工作区之外的路径") from e
    except (OSError, RuntimeError) as e:
        raise PermissionError("无法安全解析该路径") from e

    return resolved
