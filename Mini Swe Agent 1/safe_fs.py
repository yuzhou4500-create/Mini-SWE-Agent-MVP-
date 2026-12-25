"""向后兼容转发层：实际实现已封装至 yuzhou_agent.safe_fs。"""

from yuzhou_agent.safe_fs import (
    MAX_READ_BYTES,
    MAX_WRITE_BYTES,
    safe_list_entries,
    safe_list_files,
    safe_move_file,
    safe_read_file,
    safe_write_file,
)

__all__ = [
    "MAX_READ_BYTES",
    "MAX_WRITE_BYTES",
    "safe_list_entries",
    "safe_list_files",
    "safe_move_file",
    "safe_read_file",
    "safe_write_file",
]
