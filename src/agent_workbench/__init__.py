"""AgentWorkbench · 多 Agent 研究与评测平台（自研编排循环）."""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _resolve_version() -> str:
    """优先读取源码树 pyproject.toml（开发/worktree 场景），否则用安装元数据."""
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    try:
        match = re.search(
            r'(?m)^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8")
        )
        if match:
            return match.group(1)
    except OSError:
        pass
    try:
        return version("agent-workbench")
    except PackageNotFoundError:  # 源码直跑未安装时回退
        return "0.0.0.dev"


__version__ = _resolve_version()
