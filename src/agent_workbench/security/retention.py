"""轨迹保留策略（SEC-13）：保留期读取 + 过期任务目录清理.

保留期优先级：Settings.trace_retention_days → 环境变量 AW_TRACE_RETENTION_DAYS
→ Settings.retention_days（HYG-05 通用保留期，config 负责人已落字段）→ 默认 30 天。
清理以 trace.jsonl 的最后写入时间为龄期依据；无轨迹的目录不动。
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

DEFAULT_RETENTION_DAYS = 30
_SECONDS_PER_DAY = 86_400
# 仅清理 32 位 hex 命名的任务目录，避免误删 artifacts 下其他含 trace.jsonl 的目录
_TASK_DIR_RE = re.compile(r"[0-9a-f]{32}")


def retention_days(settings: Any = None) -> int:
    value = getattr(settings, "trace_retention_days", None)
    if value is None:
        value = os.environ.get("AW_TRACE_RETENTION_DAYS")
    if value is None:
        value = getattr(settings, "retention_days", None)
    if value is None:
        return DEFAULT_RETENTION_DAYS
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return days if days > 0 else DEFAULT_RETENTION_DAYS


def purge_expired_traces(
    artifacts_dir: Path, days: int | None = None, now: float | None = None
) -> list[Path]:
    """删除超过保留期的任务目录（含 trace.jsonl 者），返回被删目录列表."""
    if days is None:
        days = retention_days()
    if days <= 0:
        return []
    cutoff = (time.time() if now is None else now) - days * _SECONDS_PER_DAY
    removed: list[Path] = []
    root = Path(artifacts_dir)
    if not root.is_dir():
        return removed
    for task_dir in sorted(root.iterdir()):
        trace = task_dir / "trace.jsonl"
        if (
            _TASK_DIR_RE.fullmatch(task_dir.name)
            and task_dir.is_dir()
            and trace.is_file()
            and trace.stat().st_mtime < cutoff
        ):
            shutil.rmtree(task_dir)
            removed.append(task_dir)
    return removed
