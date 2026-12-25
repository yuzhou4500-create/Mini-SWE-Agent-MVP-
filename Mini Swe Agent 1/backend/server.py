"""向后兼容转发层：实际实现已封装至 yuzhou_agent.server。"""

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from yuzhou_agent.server import create_server, main, run_server

__all__ = ["create_server", "main", "run_server"]

if __name__ == "__main__":
    main()
