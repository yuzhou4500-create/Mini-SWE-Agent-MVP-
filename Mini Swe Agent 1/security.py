"""向后兼容转发层：实际实现已封装至 yuzhou_agent.security。"""

from yuzhou_agent.security import SAFE_ROOT, resolve_safe_path

__all__ = ["SAFE_ROOT", "resolve_safe_path"]
