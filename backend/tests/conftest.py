"""CODE-07：显式把 backend/ 加入 sys.path.

`tests.helpers` / `app` 的导入不再依赖 pytest 恰好把 backend/ 插入 sys.path
（从任意 cwd、任意调用方式启动都成立）。
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = str(Path(__file__).resolve().parents[1])
_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
sys.path.insert(0, _SRC)
